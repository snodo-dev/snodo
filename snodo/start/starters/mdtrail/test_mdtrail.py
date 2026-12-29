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


if __name__ == "__main__":
    unittest.main()
