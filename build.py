from dataclasses import dataclass
from jinja2 import Environment, FileSystemLoader, Template
import yaml
import os
from datetime import datetime, timedelta
import markdown
from markdown.extensions import fenced_code, tables
from markdown.preprocessors import Preprocessor
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor
import re
import shutil
from bs4 import BeautifulSoup
from itertools import groupby
from operator import attrgetter
from urllib.parse import urlparse
import uuid
import xml.etree.ElementTree as ET
from typing import Any
from PIL import Image
from PIL.ExifTags import TAGS

from latex_wrangle import LatexExtension

# External links configuration
EXTERNAL_LINKS = {
    "github": "https://github.com/JoshEngels",
    "twitter": "https://twitter.com/JoshAEngels",
    "scholar": "https://scholar.google.com/",
    "email": "mailto:josh.adam.engels@gmail.com",
}

# Talks configuration: slug -> PDF filename in src/talks.
# Each entry is served at /<slug> with a redirect to the hosted PDF.
TALKS = {
    "pragmatic-vision": "pragmatic-vision.pdf",
    "developing-areas": "developing-areas.pdf",
    "sae-progress-limitations": "sae-progress-limitations.pdf",
    "not-all-linear": "not-all-linear.pdf",
}


class FootnoteDataAttributeExtension(Extension):
    def extendMarkdown(self, md):
        md.treeprocessors.register(
            FootnoteDataAttributeProcessor(md), "footnote_data_attr", 5
        )


class FootnoteDataAttributeProcessor(Treeprocessor):
    def run(self, root):
        # Find all anchor tags that are footnote references and capture HTML
        for ref in root.findall('.//a[@class="footnote-ref"]'):
            href = ref.get("href", "")
            if href.startswith("#fn:"):
                footnote_id = href[4:]
                footnote = root.find(
                    f'.//div[@class="footnote"]//li[@id="fn:{footnote_id}"]'
                )
                if footnote is not None:
                    # Serialize footnote li HTML and extract inner contents
                    raw_html = ET.tostring(footnote, encoding="unicode", method="html")
                    soup = BeautifulSoup(raw_html, "html.parser")
                    # inner HTML of the <li>
                    inner_html = "".join(str(child) for child in soup.li.contents)
                    # Attach the HTML as a data attribute
                    ref.set("data-footnote", inner_html)
        return root


@dataclass
class PostMeta:
    label: str
    title: str
    date: datetime
    description: str  # abstract that shows up at the top of the post
    math: bool  # whether latex is included
    tags: list[str]  # a list of tags, e.g. ["computing", "civilisation"]
    type: list[str] | None = (
        None  # a hierarchical list of subtypes, e.g. ["book reviews", "fiction"]
    )
    sublist: list[str] | None = (
        None  # for short review posts, a list of books reviewed, to list on main page
    )
    coauthors: list[str] | None = None  # a list of coauthors
    prequel: str | None = None  # label of the post that is the prequel to this one
    sequel: str | None = None  # label of the post that is the sequel to this one
    elsewhere: list[str] | None = (
        None  # a list of links to other places where this post has been published
    )
    word_count: int | None = None  # Word count of the post content
    hide_meta: bool = False  # whether to hide the date/word-count meta line


@dataclass
class Post:
    meta: PostMeta
    content: str


def default_post_url(label: str) -> str:
    return f"{label}/"


def load_metas(path: str = "src/meta.yaml") -> list[PostMeta]:
    with open(path, "r") as f:
        raw_metas = yaml.load(f, Loader=yaml.FullLoader)
    return [PostMeta(**meta) for meta in raw_metas]


def load_posts(path: str = "src") -> list[Post]:
    try:
        metas = load_metas()
    except FileNotFoundError:
        print(f"Error: Meta file not found.")
        return []
    except yaml.YAMLError:
        print(f"Error: Invalid YAML in meta file.")
        return []

    posts = []
    for meta in metas:
        try:
            with open(f"{path}/{meta.label}.md", "r") as f:
                content = f.read()
            posts.append(Post(meta, content))
        except FileNotFoundError:
            print(
                f"Warning: Source file for '{meta.label}' not found, searched at '{path}/{meta.label}.md'. Skipping."
            )
        except IOError as e:
            print(f"Error reading file for '{meta.label}': {str(e)}. Skipping.")

    return posts


def collect_images(content):
    """Extract image references from markdown content."""
    image_pattern = r"!\[.*?\]\((.*?)\)"
    return re.findall(image_pattern, content)


def copy_images(post, images, out_dir):
    """Copy images to post-specific asset folder and update references."""
    post_assets_dir = os.path.join(out_dir, post.meta.label, "assets")
    os.makedirs(post_assets_dir, exist_ok=True)

    for img_path in images:
        src_path = os.path.join("src", img_path)
        dst_path = os.path.join(post_assets_dir, os.path.basename(img_path))
        shutil.copy2(src_path, dst_path)

        # Update image reference in content
        relative_path = os.path.join("assets", os.path.basename(img_path))
        post.content = post.content.replace(img_path, relative_path)


def process_images(posts, out_dir):
    """Process images for all posts."""
    for post in posts:
        images = collect_images(post.content)
        copy_images(post, images, out_dir)


def generate_toc(html_content: str, include_h1: bool = True):
    soup = BeautifulSoup(html_content, "html.parser")
    headers = soup.find_all(
        (["h1"] if include_h1 else []) + ["h2", "h3", "h4", "h5", "h6"]
    )
    toc = []
    for i, header in enumerate(headers):
        header_id = f"section-{i}"
        header["id"] = header_id
        toc.append({"level": int(header.name[1]), "text": header.text, "id": header_id})
    return toc, str(soup)


def remove_first_h1(markdown_content):
    """Remove the first top-level heading if it's at the start of the content."""
    lines = markdown_content.split("\n")
    if lines and lines[0].startswith("# "):
        return "\n".join(lines[1:]).strip()
    return markdown_content


def add_br_before_footnotes(html_content):
    """Add a <br> tag before the footnotes section."""
    soup = BeautifulSoup(html_content, "html.parser")

    # Find the footnote div
    footnote_div = soup.find("div", class_="footnote")
    if footnote_div:
        # Find the <ol> element inside footnote
        ol_element = footnote_div.find("ol")
        if ol_element:
            # Create a <br> element
            br_tag = soup.new_tag("br")
            # Insert the <br> before the <ol> element
            ol_element.insert_before(br_tag)

    return str(soup)


def format_paper_entries(html_content):
    """Structure paper entries on the papers page.

    Each paper is a <p> whose source lines are title/authors/venue/links.
    Split them onto their own lines and tag the venue line so it can be styled.
    """
    soup = BeautifulSoup(html_content, "html.parser")

    for p in soup.find_all("p"):
        first_tag = next((c for c in p.children if getattr(c, "name", None)), None)
        if first_tag is None or first_tag.name != "strong":
            continue
        lines = [line.strip() for line in p.decode_contents().split("\n")]
        if len(lines) < 4:
            continue
        title, authors, venue = lines[0], lines[1], lines[2]
        links = " ".join(lines[3:])
        p.name = "div"
        p["class"] = p.get("class", []) + ["paper-entry"]
        new_inner = BeautifulSoup(
            f'<span class="paper-header">'
            f'<span class="paper-title">{title}</span>'
            f'<span class="paper-meta">{venue}</span>'
            f'</span>'
            f'<span class="paper-authors">{authors}</span>'
            f'<span class="paper-links">{links}</span>',
            "html.parser",
        )
        p.clear()
        for child in list(new_inner.contents):
            p.append(child)

    return str(soup)


def format_date_with_ordinal(date_obj):
    """Format date with ordinal suffix (1st, 2nd, 3rd, etc.)"""
    day = date_obj.day
    if 4 <= day <= 20 or 24 <= day <= 30:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}[day % 10]

    return date_obj.strftime(f"%-d{suffix} %B %Y")


def generate_html(
    posts: list[Post], templates_dir: str = "templates", out_dir: str = "out"
):
    jinja_env = Environment(loader=FileSystemLoader(templates_dir))
    jinja_env.filters["format_date"] = format_date_with_ordinal

    process_images(posts, out_dir)
    context = prepare_common_context()
    sorted_posts = create_post_groupings(posts)

    # Process hiking photos
    photo_groups = process_hiking_photos()

    generate_main_page(jinja_env, sorted_posts, context, out_dir)

    for post in posts:
        # Pass photo groups to hiking page
        extra_context = {}
        if post.meta.label == "hiking":
            extra_context["photo_groups"] = photo_groups
        generate_post_page(jinja_env, post, context, out_dir, posts, extra_context)


def generate_post_page(
    env: Environment, post: Post, context: dict, out_dir: str, posts: list[Post], extra_context: dict = None
):
    post_template = env.get_template("post.html")

    extensions, latex_ext = get_markdown_extensions(post.meta)
    md = markdown.Markdown(extensions=extensions)

    post_content = prepare_post_content(post, md)
    toc, post_content_html = generate_toc(post_content)

    # Merge extra context
    if extra_context:
        context = {**context, **extra_context}

    post_html = render_post_content(
        post_template, post, post_content_html, toc, context, posts
    )

    if post.meta.math and latex_ext:
        post_html = latex_ext.restore_latex(post_html)

    post_dir = os.path.join(out_dir, post.meta.label)
    os.makedirs(post_dir, exist_ok=True)
    write_to_file(os.path.join(post_dir, "index.html"), post_html)


def prepare_common_context():
    return {
        "pages": [{"url": "index.html", "title": "Home"}],
        "current_year": datetime.now().year,
        "author_name": "Your Name",  # Replace with your actual name or make this configurable
    }


@dataclass
class PostGroupings:
    posts_by_year: list[dict[str, list[Post]]]
    posts_by_tag: list[dict[str, list[Post]]]


def create_post_groupings(posts: list[Post]) -> PostGroupings:
    for post in posts:
        if len(post.meta.tags) == 0:
            post.meta.tags = ["[untagged]"]

    sorted_posts = sorted(posts, key=lambda x: x.meta.date, reverse=True)

    posts_by_year = []
    for year, year_posts in groupby(sorted_posts, key=lambda x: x.meta.date.year):
        posts_by_year.append({"year": year, "posts": list(year_posts)})

    # posts may have many tags!
    posts_by_tag = []
    tags = set()
    for post in posts:
        for tag in post.meta.tags:
            tags.add(tag)
    for tag in tags:
        posts_by_tag.append(
            {
                "tag": tag,
                "posts": sorted(
                    [post for post in posts if tag in post.meta.tags],
                    key=lambda x: x.meta.date,
                    reverse=True,
                ),
            }
        )
    posts_by_tag.sort(key=lambda tag_di: len(tag_di["posts"]), reverse=True)

    return PostGroupings(posts_by_year, posts_by_tag)


def generate_main_page(
    jinja_env: Environment, post_groupings: PostGroupings, context: dict, out_dir: str
):
    main_template = jinja_env.get_template("main.html")
    main_content = render_main_content(
        main_template, post_groupings.posts_by_year, context
    )

    write_to_file(os.path.join(out_dir, "index.html"), main_content)

    toc, main_content = generate_toc(main_content, include_h1=False)
    main_html = render_main_content_with_toc(
        main_template, post_groupings, context, toc
    )

    write_to_file(os.path.join(out_dir, "index.html"), main_html)


def render_main_content(
    jinja_template: Template, posts_by_year: list[dict[str, list[Post]]], context: dict
):
    return jinja_template.render(
        posts_by_year=posts_by_year, use_mathjax=False, is_index=True, **context
    )


def render_main_content_with_toc(
    template: Template,
    post_groupings: PostGroupings,
    context: dict,
    toc: list[dict[str, str]],
):
    return template.render(
        posts_by_year=post_groupings.posts_by_year,
        posts_by_tag=post_groupings.posts_by_tag,
        use_mathjax=False,
        is_index=True,
        toc=toc,
        **context,
    )


def prepare_post_content(post: Post, md: markdown.Markdown):
    post.content = remove_first_h1(post.content)
    post_content_html = md.convert(post.content)

    # Add <br> before footnotes
    post_content_html = add_br_before_footnotes(post_content_html)

    if post.meta.label == "papers":
        post_content_html = format_paper_entries(post_content_html)

    # Calculate word count
    word_count = len(post.content.split())
    post.meta.word_count = word_count  # Add word count to post metadata

    return post_content_html


def render_post_content(
    template: Template,
    post: Post,
    post_content_html: str,
    toc: list[dict[str, str]],
    context: dict,
    posts: list[Post],
):
    # don't include old blog in "elsewhere" category
    post.meta.elsewhere = (
        [
            link
            for link in post.meta.elsewhere
            if (
                "www.strataoftheworld.com" not in link
                and "strataoftheworld.blogspot.com" not in link
            )
        ]
        if post.meta.elsewhere
        else None
    )

    return template.render(
        post=post,
        post_content=post_content_html,
        use_mathjax=post.meta.math,
        is_index=False,
        toc=toc,
        get_post_title=lambda label: get_post_title(label, posts),
        get_domain=get_domain,
        **context,
    )


def write_to_file(path: str, content: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def copy_css(templates_dir: str = "templates", out_dir: str = "out"):
    with open(f"{templates_dir}/style.css", "r") as f:
        css = f.read()
    if not os.path.exists(f"{out_dir}/css"):
        os.makedirs(f"{out_dir}/css")
    with open(f"{out_dir}/css/style.css", "w") as f:
        f.write(css)

def copy_images_2(src_dir: str = "src", out_dir: str = "out"):
    """Copy images directory to the output directory."""
    src_images_dir = os.path.join(src_dir, "images")
    dst_images_dir = os.path.join(out_dir, "images")
    if os.path.exists(src_images_dir):
        shutil.copytree(src_images_dir, dst_images_dir, dirs_exist_ok=True)
    else:
        print(f"Warning: Images directory not found: {src_images_dir}")


def copy_favicons(src_dir: str = "src", out_dir: str = "out"):
    """Copy favicons directory to the output directory."""
    src_favicons_dir = os.path.join(src_dir, "favicons")
    dst_favicons_dir = os.path.join(out_dir, "favicons")

    if os.path.exists(src_favicons_dir):
        # Remove existing favicons directory if it exists
        if os.path.exists(dst_favicons_dir):
            shutil.rmtree(dst_favicons_dir)

        # Copy the entire favicons directory
        shutil.copytree(src_favicons_dir, dst_favicons_dir)
    else:
        print(f"Warning: Favicons directory not found: {src_favicons_dir}")


def generate_external_link_redirects(out_dir: str = "out"):
    """Generate HTML redirect pages for external links."""
    for link_name, target_url in EXTERNAL_LINKS.items():
        link_dir = os.path.join(out_dir, link_name)
        os.makedirs(link_dir, exist_ok=True)

        # Create HTML redirect page
        redirect_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Redirecting to {link_name.title()}</title>
    <meta http-equiv="refresh" content="0; url={target_url}">
    <link rel="canonical" href="{target_url}">
    <script>window.location.href = "{target_url}";</script>
</head>
<body>
    <p>Redirecting to <a href="{target_url}">{link_name.title()}</a>...</p>
    <p>If you are not redirected automatically, <a href="{target_url}">click here</a>.</p>
</body>
</html>"""

        with open(os.path.join(link_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(redirect_html)



def generate_talk_pages(src_dir: str = "src", out_dir: str = "out"):
    """Copy talk PDFs and generate clean-URL redirect pages for each talk."""
    talks_src_dir = os.path.join(src_dir, "talks")

    for slug, filename in TALKS.items():
        src_path = os.path.join(talks_src_dir, filename)
        if not os.path.exists(src_path):
            print(f"Warning: Talk PDF not found: {src_path}")
            continue

        # Serve the PDF at the root, e.g. /developing-areas.pdf
        shutil.copy2(src_path, os.path.join(out_dir, filename))

        # Keep /<slug> redirecting to the PDF so the clean (old) link still works
        talk_dir = os.path.join(out_dir, slug)
        os.makedirs(talk_dir, exist_ok=True)

        target = f"/{filename}"
        redirect_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Redirecting...</title>
    <meta http-equiv="refresh" content="0; url={target}">
    <link rel="canonical" href="{target}">
    <script>window.location.href = "{target}";</script>
</head>
<body>
    <p>Redirecting to <a href="{target}">the PDF</a>...</p>
    <p>If you are not redirected automatically, <a href="{target}">click here</a>.</p>
</body>
</html>"""

        with open(os.path.join(talk_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(redirect_html)


def get_photo_timestamp(photo_path: str) -> datetime:
    """Extract timestamp from photo EXIF data."""
    try:
        img = Image.open(photo_path)
        exif_data = img._getexif()
        if exif_data:
            for tag_id, value in exif_data.items():
                tag = TAGS.get(tag_id, tag_id)
                if tag == "DateTimeOriginal":
                    return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
        # Fallback to file modification time
        return datetime.fromtimestamp(os.path.getmtime(photo_path))
    except Exception as e:
        print(f"Error reading timestamp from {photo_path}: {e}")
        return datetime.fromtimestamp(os.path.getmtime(photo_path))


def group_photos_by_time(photos_dir: str = "src/hiking_photos", gap_days: int = 5):
    """Group photos where consecutive photos are within gap_days of each other."""
    if not os.path.exists(photos_dir):
        return []

    # Get all photo files
    photo_files = [f for f in os.listdir(photos_dir)
                   if f.lower().endswith(('.jpg', '.jpeg', '.png', '.heic'))]

    if not photo_files:
        return []

    # Extract timestamps
    photos_with_time = []
    for photo in photo_files:
        photo_path = os.path.join(photos_dir, photo)
        timestamp = get_photo_timestamp(photo_path)
        photos_with_time.append((photo, timestamp))

    # Sort by timestamp
    photos_with_time.sort(key=lambda x: x[1])

    # Group by connected components (within gap_days)
    groups = []
    current_group = [photos_with_time[0]]

    for i in range(1, len(photos_with_time)):
        photo, timestamp = photos_with_time[i]
        prev_photo, prev_timestamp = photos_with_time[i-1]

        # Check if within gap_days of the previous photo
        if (timestamp - prev_timestamp).days <= gap_days:
            current_group.append((photo, timestamp))
        else:
            # Start a new group
            groups.append(current_group)
            current_group = [(photo, timestamp)]

    # Add the last group
    if current_group:
        groups.append(current_group)

    return groups


def load_photo_group_names(names_file: str = "src/photo_groups.yaml"):
    """Load photo group names from YAML file."""
    if os.path.exists(names_file):
        with open(names_file, "r") as f:
            return yaml.load(f, Loader=yaml.FullLoader) or {}
    return {}


def process_hiking_photos(photos_dir: str = "src/hiking_photos",
                         out_dir: str = "out/hiking/photos"):
    """Process hiking photos and copy to output directory."""
    groups = group_photos_by_time(photos_dir)
    group_names = load_photo_group_names()
    print(group_names)

    # Create output directory
    os.makedirs(out_dir, exist_ok=True)

    # Process groups
    group_data = []
    for group in groups:
        # Get earliest timestamp in group
        earliest_timestamp = min(ts for _, ts in group)
        timestamp_str = earliest_timestamp.strftime("%Y-%m-%d")  # Date only

        # Look up group name or use timestamp
        group_name = group_names.get(timestamp_str, timestamp_str)

        # Copy photos to output directory
        photo_paths = []
        for photo, _ in group:
            src_path = os.path.join(photos_dir, photo)
            dst_path = os.path.join(out_dir, photo)
            shutil.copy2(src_path, dst_path)
            photo_paths.append(f"photos/{photo}")

        group_data.append({
            "name": group_name,
            "timestamp": timestamp_str,
            "photos": photo_paths,
            "count": len(photo_paths),
            "date": earliest_timestamp  # Keep full datetime for sorting
        })

    # Sort by date, most recent first
    group_data.sort(key=lambda x: x["date"], reverse=True)

    return group_data


def copy_standalone_page(name: str, src_dir: str = "src", out_dir: str = "out"):
    """Copy a self-contained page directory (src/<name>) through untouched."""
    src_page_dir = os.path.join(src_dir, name)
    dst_page_dir = os.path.join(out_dir, name)
    if os.path.exists(src_page_dir):
        shutil.copytree(src_page_dir, dst_page_dir, dirs_exist_ok=True)


def main():
    posts = load_posts()
    generate_html(posts)
    copy_css()
    copy_favicons()
    copy_images_2()
    copy_standalone_page("chess")
    copy_standalone_page("risk_report_plot")
    copy_standalone_page("azspcs-metr-dump")
    generate_external_link_redirects()
    generate_talk_pages()


def get_post_title(label: str, posts: list[Post]) -> str:
    for post in posts:
        if post.meta.label == label:
            return post.meta.title
    return label  # fallback to label if title not found


def get_domain(url: str) -> str:
    return urlparse(url).netloc


def get_markdown_extensions(meta: PostMeta):
    """Return a list of markdown extensions and a possible LatexExtension instance."""
    base_exts: list[Any] = [
        "fenced_code",
        "tables",
        "sane_lists",
        "footnotes",
    ]

    latex_ext: LatexExtension | None = None
    if meta.math:
        latex_ext = LatexExtension()
        base_exts.append(latex_ext)

    # Custom tree-processors (footnotes)
    base_exts.append(FootnoteDataAttributeExtension())
    return base_exts, latex_ext


if __name__ == "__main__":
    main()
