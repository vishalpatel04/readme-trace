import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from readme_trace import audit, main


class TraceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()

    def write(self, filename, content=""):
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def findings(self, content):
        self.write("README.md", content)
        return audit(self.root)[2]

    def test_file_cannot_be_traversed_as_a_directory(self):
        self.write("photo.png")
        self.write("docs/index.txt")
        paths = ["photo.png/", "photo.png/..", "photo.png/.", "photo.png/child",
                 "photo.png", "docs/", "docs/../photo.png"]
        findings = self.findings("\n".join(f"[link]({path})" for path in paths))
        self.assertEqual([(f.line, f.reason) for f in findings],
                         [(line, "not a directory") for line in range(1, 5)])

    def test_case_sensitive_even_on_mac(self):
        self.write("docs/Photo.png")
        f, = self.findings("![cat](docs/photo.png)")
        self.assertEqual((f.reason, f.suggestion), ("wrong case", "Photo.png"))

    def test_duplicate_and_formatted_headings(self):
        self.write("guide.md", "# **Run** now!\n# Run now\n# Run now")
        self.assertEqual(self.findings("[run](guide.md#run-now-2)"), [])

    def test_anchor_suggestion(self):
        f, = self.findings("Getting started\n---\n[go](#getting-start)")
        self.assertEqual((f.line, f.suggestion), (3, "#getting-started"))

    def test_reference_definition_and_linked_image(self):
        self.write("doc.md")
        f, = self.findings("[![x](logo.jpg)][guide]\n\n[guide]: doc.md")
        self.assertEqual(f.target, "logo.jpg")
        self.assertEqual(audit(self.root)[:2], (2, 2))

    def test_skip_code_and_network(self):
        self.write("README.md", "`[x](none)` [web](https://example.org) [mail](mailto:x@y.org)\n"
                  "~~~md\n![x](none)\n~~~\n[cdn](//example.org)")
        self.assertEqual(audit(self.root), (1, 0, []))

    def test_root_relative_and_encoded(self):
        self.write("my photo.png")
        self.write("docs/guide.md", "![x](../my%20photo.png?size=2) [x](</my photo.png>)")
        self.assertEqual(audit(self.root), (1, 2, []))

    def test_escape(self):
        f, = self.findings("[outside](%2e%2e/private.md)")
        self.assertEqual(f.reason, "outside root")

    def test_symlink(self):
        try:
            (self.root / "escape").symlink_to(self.root.parent, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        f, = self.findings("[outside](escape/private.md)")
        self.assertEqual(f.reason, "symlink")

    def test_index(self):
        self.write("README.md", "![a](test.png)")
        self.write("test.png")
        self.write("scratch.md", "[missing](x)")
        for args in (["init", "-q"], ["add", "README.md"]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        files, links, findings = audit(self.root, True)
        self.assertEqual((files, links, findings[0].reason), (1, 1, "untracked"))
        subprocess.run(["git", "add", "test.png"], cwd=self.root, check=True)
        self.assertEqual(audit(self.root, True), (1, 1, []))

    def test_json_and_exit_codes(self):
        self.write("README.md", "hello\n[bad](missing.md)")
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main([str(self.root), "--json"]), 1)
        self.assertEqual(json.loads(out.getvalue())["findings"][0]["line"], 2)
        self.write("missing.md")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(self.root)]), 0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(self.root / "unknown")]), 2)

    def test_table(self):
        f, = self.findings("| x |\n| --- |\n| [doc](absent.md) |")
        self.assertEqual(f.line, 3)

    def test_not_directory(self):
        self.write("abc")
        f, = self.findings("[x](abc/x)")
        self.assertEqual(f.reason, "not a directory")


if __name__ == "__main__":
    unittest.main()
