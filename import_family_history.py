"""Validate and install a local static family history export."""
import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from urllib.parse import unquote, urlsplit

PREFIX = "/family-history/"
TEXT = set("html css js json txt".split())
ALLOWED = TEXT | set("jpg jpeg png svg ttf woff woff2 ico webp".split())
BLOCKED = set("archive.json package.json pnpm-lock.yaml project_notes.md agents.md claude.md readme.md cname".split())
# Real local paths only: Next.js's own runtime contains "/ROOT/" and "file:///${...}".
MARKERS = re.compile(r"/engels-stahler/|(?i:dengels0070\.github\.io)|(?i:file:///?[a-z0-9])|/Users/|/root/|/home/")
FILE_LIMIT, EXPORT_LIMIT, SITE_LIMIT = 95_000_000, 700_000_000, 950_000_000
CSS_URL = re.compile(r"""\burl\s*\(\s*(?:"([^"]*)"|'([^']*)'|([^'")]*))\s*\)""", re.I)


def directory(path, optional=False):
    if path.is_symlink():
        raise ValueError(f"symlink forbidden: {path}")
    if not path.is_dir() and not (optional and not path.exists()):
        raise ValueError(f"expected directory: {path}")


def files(root, skip=None, export=False):
    """Walk without following links or silently skipping unreadable directories."""
    for path in root.iterdir():
        if path == skip:
            continue
        if export and (path.name.startswith(".") or path.name.lower() in BLOCKED):
            raise ValueError(f"hidden or source entry: {path}")
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            yield from files(path, export=export)
        elif stat.S_ISREG(info.st_mode):
            yield path, info.st_size
        else:
            raise ValueError(f"symlink or special file: {path}")


def check_url(raw, page, names, media=False):
    raw = raw.strip()
    if "\\" in raw or raw.startswith("///"):
        raise ValueError(f"{page}: invalid URL {raw!r}")
    url = urlsplit(raw)
    if url.scheme or url.netloc:
        if not media and url.scheme.lower() != "file":
            return
        raise ValueError(f"{page}: expected local URL {raw!r}")
    path = url.path
    if not path and not media:
        return
    parts = page.split("/")[:-1]
    if path.startswith("/"):
        if not raw.startswith(PREFIX):
            raise ValueError(f"{page}: URL outside {PREFIX}: {raw}")
        parts = []
        path = path[len(PREFIX):]
    path = unquote(path, errors="strict")
    for part in path.split("/"):
        if part == "..":
            if not parts:
                raise ValueError(f"{page}: URL escapes export: {raw}")
            parts.pop()
        elif part and part != ".":
            parts.append(part)
    target = "/".join(parts)
    if not media and (target not in names or path.split("/")[-1] in ("", ".", "..")):
        target = "/".join(parts + ["index.html"])
    if target not in names:
        raise ValueError(f"{page}: missing file for {raw!r}")


class Page(HTMLParser):
    def __init__(self, name, names):
        super().__init__()
        self.name = name
        self.names = names
        self.builds = []
        self.archive = None
        self.capturing = False

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src"):
                check_url(value or "", self.name, self.names)
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("name") == "family-build":
            self.builds.append(attrs.get("content"))
        if self.name == "index.html" and tag == "script" and attrs.get("id") == "archive":
            if self.archive is not None or attrs.get("type") != "application/json":
                raise ValueError("index.html: invalid or duplicate archive script")
            self.archive = ""
            self.capturing = True

    def handle_data(self, data):
        if self.capturing:
            self.archive += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.capturing = False


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def parse_json(text, label):
    def invalid(value):
        raise ValueError(f"invalid JSON constant {value}")

    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=invalid)
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from exc


def check_archive(text, names):
    archive = parse_json(text, "index.html archive") if text is not None else []
    pending = [archive]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for key, value in item.items():
                # People without a portrait have an empty img value.
                if key in ("img", "thumb") and isinstance(value, str) and value:
                    check_url(value, "index.html", names, media=True)
                pending.append(value)
    # Decode JSON escapes and include references in fields other than img and thumb.
    decoded = json.dumps(archive, ensure_ascii=False)
    for name in names:
        if name.startswith("media/") and not re.search(re.escape(name) + r"(?![\w./-])", decoded):
            raise ValueError(f"unreferenced archive media: {name}")


def validate(source, out, dest):
    sizes = {}
    for path, size in files(source, export=True):
        if path.suffix.lower()[1:] not in ALLOWED:
            raise ValueError(f"forbidden extension: {path}")
        if size > FILE_LIMIT:
            raise ValueError(f"file exceeds 95 MB: {path}")
        sizes[path.relative_to(source).as_posix()] = size

    total = sum(sizes.values())
    if total > EXPORT_LIMIT:
        raise ValueError("export exceeds 700 MB")
    if out.exists() and total + sum(size for _, size in files(out, skip=dest)) > SITE_LIMIT:
        raise ValueError("post-import site exceeds 950 MB")
    for required in ("index.html", "version.json"):
        if required not in sizes:
            raise ValueError(f"missing {required}")

    hashes = {}
    for name in sizes:
        data = (source / name).read_bytes()
        hashes[name] = hashlib.sha256(data).digest()
        ext = name.rsplit(".", 1)[1].lower()
        if ext not in TEXT:
            continue
        text = data.decode("utf-8")
        marker = MARKERS.search(text)
        if marker:
            raise ValueError(f"{name}: forbidden marker {marker[0]}")
        if name == "version.json":
            version = parse_json(text, name)
            if (not isinstance(version, dict) or set(version) != {"build"}
                    or not isinstance(version["build"], str)
                    or not re.fullmatch("[0-9a-f]{12}", version["build"])):
                raise ValueError("version.json must contain only build (12 lowercase hex digits)")
        elif ext == "html":
            page = Page(name, sizes)
            page.feed(text)
            page.close()
            if name == "index.html":
                builds = page.builds
                check_archive(page.archive, sizes)
        elif ext == "css":
            for match in CSS_URL.finditer(re.sub(r"/\*.*?\*/", "", text, flags=re.S)):
                check_url(next(group for group in match.groups() if group is not None), name, sizes)
    if builds != [version["build"]]:
        raise ValueError("index.html: expected one family-build meta matching version.json")
    return hashes


def manifest(root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).digest()
            for path, _ in files(root)}


def install(source, dest, hashes):
    out = dest.parent
    created = not out.exists()
    out.mkdir(exist_ok=True)
    try:
        staging = Path(tempfile.mkdtemp(dir=out, prefix=".family-new-"))
        try:
            for name in hashes:
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, target)
            if manifest(staging) != hashes:
                raise ValueError("staged file hashes differ from validated export")
            backup = None
            if dest.exists():
                backup = Path(tempfile.mkdtemp(dir=out, prefix=".family-old-"))
                try:
                    dest.rename(backup / "old")
                except BaseException:
                    backup.rmdir()
                    raise
            try:
                staging.rename(dest)
            except BaseException:
                if backup:
                    # Keep the backup available if restoration itself fails.
                    (backup / "old").rename(dest)
                    backup.rmdir()
                raise
            if backup:
                shutil.rmtree(backup)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    except BaseException:
        if created and not any(out.iterdir()):
            out.rmdir()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export_dir", type=Path)
    parser.add_argument("--site-root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        for path in (args.export_dir, args.site_root):
            directory(path)
            for parent in path.parents:
                if parent.is_symlink():
                    raise ValueError(f"symlink forbidden: {parent}")
        source = args.export_dir.resolve(strict=True)
        site = args.site_root.resolve(strict=True)
        if source == site or source in site.parents or site in source.parents:
            raise ValueError("export and site root must not overlap")
        out = site / "out"
        dest = out / "family-history"
        directory(out, optional=True)
        directory(dest, optional=True)
        if dest.resolve() != dest:
            raise ValueError(f"unexpected destination: {dest}")

        new = validate(source, out, dest)
        old = manifest(dest) if dest.exists() else {}
        changed = sum(new[name] != old[name] for name in new.keys() & old.keys())
        if not args.check and new != old:
            install(source, dest, new)
        print(f"added: {len(new.keys() - old.keys())}, changed: {changed}, "
              f"removed: {len(old.keys() - new.keys())}")
        return 0
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
