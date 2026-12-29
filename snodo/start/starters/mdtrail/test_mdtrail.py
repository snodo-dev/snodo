import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mdtrail

TOOL = Path(__file__).with_name("mdtrail.py")


def run_tool(*args, cwd=None):
    return subprocess.run(  # noqa: S603 - runs this project's own CLI script
        [sys.executable, str(TOOL), *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )


class AnchorTests(unittest.TestCase):
    def test_headings_become_github_style_anchors(self):
        self.assertEqual(mdtrail.anchor("Hello, World!"), "hello-world")
        self.assertEqual(mdtrail.anchor("`code` and [link](x.md)"), "code-and-link")


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid_links_exit_zero(self):
        self.write("docs/guide.md", "# Guide\n\n## Install\n\nSee [other](../README.md#run).\n")
        self.write("README.md", "# Readme\n\n## Run\n\nBack to [guide](docs/guide.md#install).\n")
        result = run_tool("docs", "README.md", cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skipped 0 web or mail link(s).", result.stdout)

    def test_dead_file_and_heading_links_are_reported(self):
        self.write("docs/guide.md", "# Guide\n\nSee [missing](../nope.md).\nSee [bad](#not-there).\n")
        result = run_tool("docs", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        lines = result.stdout.splitlines()
        self.assertIn("docs/guide.md:3: dead link: ../nope.md", "\n".join(lines))
        self.assertIn("docs/guide.md:4: dead link: #not-there", "\n".join(lines))

    def test_code_blocks_and_inline_code_are_ignored(self):
        self.write(
            "README.md",
            "# Readme\n\n`[inline](missing.md)`\n\n```\n[fenced](missing.md)\n```\n\n"
            "[real](missing.md)\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("dead link"), 1)
        self.assertIn("README.md:9: dead link: missing.md", result.stdout)

    def test_web_and_mail_links_are_skipped_and_counted(self):
        self.write(
            "README.md",
            "# Readme\n\n[site](https://example.com) and [mail](mailto:a@example.com).\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Skipped 2 web or mail link(s).", result.stdout)

    def test_missing_path_exits_two(self):
        result = run_tool(self.root / "absent")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no such path", result.stderr)


    def test_non_markdown_file_fragment_is_ignored(self):
        self.write("README.md", "# Readme\n\nSee [code](app.py#L10) and [gone](missing.py#L10).\n")
        self.write("app.py", "print('hi')\n")
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("dead link"), 1)
        self.assertIn("README.md:3: dead link: missing.py#L10", result.stdout)

    def test_other_schemes_and_protocol_relative_links_are_skipped(self):
        self.write(
            "README.md",
            "# Readme\n\n[tel](tel:123) [ftp](ftp://example.com) "
            "[vs](vscode:foo) [cdn](//cdn.example.com/x).\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skipped 4 web or mail link(s).", result.stdout)

    def test_html_id_and_name_are_anchors(self):
        self.write(
            "README.md",
            "# Readme\n\n<a id=\"here\"></a>\n"
            "<a name='there'></a>\n\n"
            "[here](#here) [there](#there) [gone](#not-there)\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("dead link"), 1)
        self.assertIn("README.md:6: dead link: #not-there", result.stdout)

    def test_html_anchors_inside_code_are_ignored(self):
        self.write(
            "README.md",
            "# Readme\n\n`<a id=\"inline\"></a>`\n\n```html\n"
            "<a name=\"fenced\"></a>\n```\n\n"
            "[inline](#inline) [fenced](#fenced)\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("README.md:9: dead link: #inline", result.stdout)
        self.assertIn("README.md:9: dead link: #fenced", result.stdout)

    def test_link_target_with_a_pair_of_parentheses(self):
        self.write("b_(c).md", "# File\n")
        self.write("README.md", "# Readme\n\n[ok](b_(c).md) [bad](d_(e).md)\n")
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("dead link"), 1)
        self.assertIn("README.md:3: dead link: d_(e).md", result.stdout)

    def test_root_relative_links_start_at_cwd(self):
        self.write("docs/guide.md", "# Guide\n")
        self.write(
            "README.md",
            "# Readme\n\n[guide](/docs/guide.md) [gone](/docs/nope.md)\n",
        )
        result = run_tool("README.md", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("dead link"), 1)
        self.assertIn("README.md:3: dead link: /docs/nope.md", result.stdout)

    def test_non_utf8_file_is_reported_and_others_are_checked(self):
        self.write("good.md", "# Good\n\n[dead](missing.md)\n")
        (self.root / "bad.md").write_bytes(b"\xff\xfe")
        result = run_tool("good.md", "bad.md", cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("bad.md", result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn("good.md:3: dead link: missing.md", result.stdout)

    def test_hidden_and_node_modules_folders_are_skipped(self):
        self.write("README.md", "# Readme\n\n[guide](docs/guide.md)\n")
        self.write("docs/guide.md", "# Guide\n")
        self.write(".hidden/bad.md", "[dead](missing.md)\n")
        self.write("node_modules/pkg/bad.md", "[dead](missing.md)\n")
        result = run_tool(".", cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("dead link", result.stdout)

    def test_named_skipped_folder_is_still_searched(self):
        self.write(".hidden/bad.md", "[dead](missing.md)\n")
        self.write("node_modules/pkg/bad.md", "[dead](missing.md)\n")
        for name in (".hidden", "node_modules"):
            result = run_tool(name, cwd=self.root)
            self.assertEqual(result.returncode, 1, name + result.stdout + result.stderr)
            self.assertIn("dead link: missing.md", result.stdout)


if __name__ == "__main__":
    unittest.main()
