import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import import_family_history as importer


INDEX = """<meta content="abcdef012345" name="family-build">
<a href="https://github.com/dengels0070/engels-stahler">Credit</a>
<a href="//example.com/x"></a><a href="#here"></a>
<a href="people/?a=1#here"></a>
<script src="/family-history/_next/main.js?v=1"></script>
<script id="archive" type="application/json">
[{"nested":{"img":"media/a.jpg","thumb":"media/b.png"},"note":"media/c.jpg"}]
</script>"""


def snapshot(root):
    return {p.relative_to(root): (os.readlink(p) if p.is_symlink() else
                                  p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "export"
        self.site = self.root / "site"
        self.out = self.site / "out"
        self.dest = self.out / "family-history"
        self.dest.mkdir(parents=True)
        (self.out / "CNAME").write_text("unchanged")
        (self.dest / "old.txt").write_text("stale")
        (self.dest / "index.html").write_text("old")
        self.write("index.html", INDEX)
        self.write("version.json", '{"build":"abcdef012345"}')
        self.write("_next/main.js", "js")
        self.write("_next/style.css", """a{background:url('../media/a.jpg?q#x')}
            b{background:url(data:image/png;base64,AAAA)}""")
        self.write("people/index.html", '<img src="../media/b.png">')
        for name in ("media/a.jpg", "media/b.png", "media/c.jpg", "404.html",
                     "index.txt", "__next._tree.txt", "_test.woff2"):
            self.write(name, "fixture")

    def write(self, name, text):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def invoke(self, *flags, error=None):
        before = snapshot(self.site)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            status = importer.main([str(self.source), "--site-root", str(self.site), *flags])
        message = output.getvalue()
        self.assertEqual(status, int(error is not None), message)
        if error:
            self.assertIn(error, message)
        if error or "--check" in flags:
            self.assertEqual(snapshot(self.site), before)
        return message

    def test_check_install_and_repeat(self):
        expected = "added: 11, changed: 1, removed: 1"
        with patch.object(tempfile, "mkdtemp", side_effect=AssertionError):
            self.assertIn(expected, self.invoke("--check"))
        self.assertIn(expected, self.invoke())
        self.assertEqual(snapshot(self.source), snapshot(self.dest))
        self.assertIn("added: 0, changed: 0, removed: 0", self.invoke())
        self.assertEqual((self.out / "CNAME").read_text(), "unchanged")
        self.assertEqual(set(self.out.iterdir()), {self.out / "CNAME", self.dest})

    def test_new_site(self):
        self.site = self.root / "empty"
        self.site.mkdir()
        self.invoke("--check")
        self.invoke()
        self.assertEqual(snapshot(self.site / "out/family-history"), snapshot(self.source))

    def test_required_files(self):
        for name in ("index.html", "version.json"):
            path = self.source / name
            original = path.read_text()
            path.unlink()
            self.invoke(error=name)
            path.write_text(original)
        for version in ("{", "[]", '{"build":1}', '{"build":"ABCDEF012345"}',
                        '{"build":"123"}', '{"build":"abcdef012345","x":1}'):
            self.write("version.json", version)
            self.invoke(error="version.json")

    def test_meta(self):
        for value in (INDEX.replace("family-build", "other"), INDEX.replace("abc", "000")):
            self.write("index.html", value)
            self.invoke(error="family-build")

    def test_forbidden_entries(self):
        for name in (".env.txt", ".git/info.txt", "archive.json", "package.json",
                     "pnpm-lock.yaml", "PROJECT_NOTES.md", "AGENTS.md", "CLAUDE.md",
                     "README.md", "CNAME", "x.md", "x.ts", "x.tsx", "x.mjs", "x.pdf",
                     "x.ged", "x.sqlite", "x.js.map", "x.exe"):
            with self.subTest(name=name):
                path = self.write("deep/" + name, "")
                self.invoke(error="deep/")
                path.unlink()
                if path.parent.name == ".git":
                    path.parent.rmdir()
        os.mkfifo(self.source / "pipe.txt")
        self.invoke(error="special file")

    def test_links(self):
        for path in (self.source / "a.txt", self.dest / "nested", self.dest, self.out, self.source):
            saved = path.with_name("saved")
            if path.exists():
                path.rename(saved)
            path.symlink_to(saved)
            self.invoke(error="symlink")
            path.unlink()
            if saved.exists():
                saved.rename(path)

    def test_source_location(self):
        for self.source in (self.root, self.site, self.dest):
            self.invoke(error="overlap")
        self.source = self.out / "CNAME"
        self.invoke(error="directory")

    def test_urls(self):
        for url in ("/bad", "/family-history/missing", "../index.html",
                    "/family-history/%2e%2e/index.html", "missing.jpg?x#y"):
            for name, text in (("bad.html", f'<img src="{url}">'),
                               ("bad.css", f"a{{background:URL( '{url}' )}}")):
                with self.subTest(url=url, name=name):
                    path = self.write(name, text)
                    self.invoke(error=name)
                    path.unlink()

    def test_archive(self):
        for old, new, error in (("nested", 'bad"', "archive"),
                                ("a.jpg", "missing.jpg", "missing.jpg"),
                                ("b.png", "absent.png", "absent.png"),
                                ("media/c.jpg", "media/c.jpg.png", "unreferenced"),
                                ("media/c.jpg", "", "unreferenced")):
            self.write("index.html", INDEX.replace(old, new))
            self.invoke(error=error)

    def test_person_without_portrait(self):
        self.write("index.html", INDEX.replace('"note":', '"person":{"img":""},"note":'))
        self.invoke("--check")

    def test_next_runtime_placeholders(self):
        self.write("_next/main.js", "`/ROOT/${e}`; `file:///${encodeURIComponent(t)}`")
        self.invoke("--check")

    def test_markers(self):
        for marker in ("/engels-stahler/", "dengels0070.github.io", "file:///etc/x",
                       "/Users/", "/root/", "/home/"):
            for ext in ("html", "css", "js", "json", "txt"):
                path = self.write("bad." + ext, marker)
                self.invoke(error="forbidden marker")
                path.unlink()

    def test_limits(self):
        for limit, error in (("FILE_LIMIT", "95 MB"), ("EXPORT_LIMIT", "700 MB"),
                             ("SITE_LIMIT", "950 MB")):
            with patch.object(importer, limit, 1):
                self.invoke(error=error)
        total = sum(len(data) for data in snapshot(self.source).values() if data)
        with patch.object(importer, "SITE_LIMIT", total + len("unchanged")):
            self.invoke()

    def test_corrupt_copy(self):
        with patch.object(importer.shutil, "copyfile", lambda src, dst: dst.write_bytes(b"")):
            self.invoke(error="hashes")

    def test_rollback(self):
        rename = Path.rename

        def fail_swap(path, target):
            if path.name.startswith(".family-new-"):
                raise OSError("swap failed")
            return rename(path, target)

        with patch.object(Path, "rename", fail_swap):
            self.invoke(error="swap failed")


if __name__ == "__main__":
    unittest.main()
