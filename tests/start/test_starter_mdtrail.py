import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STARTER = ROOT / "snodo" / "start" / "starters" / "mdtrail"


class StarterMdtrailTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "mdtrail"
        shutil.copytree(STARTER, self.project)

    def run_project(self, *args):
        return subprocess.run(
            [sys.executable, *map(str, args)],
            cwd=self.project,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_starter_tests_pass_in_a_copy(self):
        result = self.run_project("-m", "unittest")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dead_file_and_heading_links_exit_one_with_lines(self):
        guide = self.project / "docs" / "guide.md"
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_text(
            "# Guide\n\n"
            "Missing [file](missing.md).\n"
            "Missing [heading](#not-here).\n"
            "Visit [site](https://example.com).\n",
            encoding="utf-8",
        )
        result = self.run_project("mdtrail.py", "docs")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("docs/guide.md:3: dead link: missing.md", result.stdout)
        self.assertIn("docs/guide.md:4: dead link: #not-here", result.stdout)
        self.assertIn("Skipped 1 web or mail link(s).", result.stdout)

    def test_web_link_is_skipped_and_counted(self):
        page = self.project / "page.md"
        page.write_text("# Page\n\nSee [site](https://example.com).\n", encoding="utf-8")
        result = self.run_project("mdtrail.py", "page.md")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skipped 1 web or mail link(s).", result.stdout)

    def test_missing_path_exits_two(self):
        result = self.run_project("mdtrail.py", "does-not-exist")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
