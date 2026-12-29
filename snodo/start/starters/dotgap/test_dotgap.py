import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).with_name("dotgap.py")


class DotgapTests(unittest.TestCase):
    def run_tool(self, env_text=None, example_text=None):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            if env_text is not None:
                (folder / ".env").write_text(env_text, encoding="utf-8")
            if example_text is not None:
                (folder / ".env.example").write_text(example_text, encoding="utf-8")
            return subprocess.run(  # noqa: S603 - fixed interpreter and local script
                [sys.executable, str(TOOL)],
                cwd=folder,
                capture_output=True,
                text=True,
            )

    def test_matching_env_exits_zero(self):
        result = self.run_tool("API_URL=https://example.com\n", "API_URL=\n")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No gaps found.", result.stdout)

    def test_missing_variable_exits_one_and_names_it(self):
        result = self.run_tool("API_URL=x\n", "API_URL=\nDATABASE_URL=\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing: DATABASE_URL (.env.example:2)", result.stdout)

    def test_empty_and_extra_variables_are_reported(self):
        result = self.run_tool("API_URL=\nDEBUG=1\n", "API_URL=\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("empty: API_URL (.env:1)", result.stdout)
        self.assertIn("only in .env: DEBUG (.env:2)", result.stdout)

    def test_comments_export_quotes_and_equals_are_understood(self):
        env_text = (
            "# comment\n"
            "\n"
            "export API_URL=\"https://example.com/?a=b\"\n"
            "DATABASE_URL='postgres://u:p@h/db?x=1'\n"
            "EMPTY_ONE=\n"
            "QUOTED_EMPTY=\"\"\n"
            "INLINE=value # a comment\n"
        )
        example_text = (
            "API_URL=\nDATABASE_URL=\nEMPTY_ONE=\n"
            "QUOTED_EMPTY=\nINLINE=\n"
        )
        result = self.run_tool(env_text, example_text)
        self.assertEqual(result.returncode, 1)
        self.assertIn("empty: EMPTY_ONE (.env:5)", result.stdout)
        self.assertIn("empty: QUOTED_EMPTY (.env:6)", result.stdout)
        self.assertNotIn("missing:", result.stdout)

    def test_named_files_via_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "local.env").write_text("ONE=1\n", encoding="utf-8")
            (folder / "sample.env").write_text("ONE=\nTWO=\n", encoding="utf-8")
            result = subprocess.run(  # noqa: S603 - fixed interpreter and local script
                [
                    sys.executable,
                    str(TOOL),
                    "--env",
                    "local.env",
                    "--example",
                    "sample.env",
                ],
                cwd=folder,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("missing: TWO (sample.env:2)", result.stdout)

    def test_unreadable_file_exits_two(self):
        result = self.run_tool("ONE=1\n", None)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot read file", result.stderr)

    def test_values_are_never_printed(self):
        env_marker = "value-from-env-123"
        example_marker = "value-from-example-456"
        result = self.run_tool(
            f"API_URL={env_marker}\nOTHER={env_marker}\n",
            f"API_URL={example_marker}\nMISSING={example_marker}\n",
        )
        self.assertEqual(result.returncode, 1)
        output = result.stdout + result.stderr
        self.assertNotIn(env_marker, output)
        self.assertNotIn(example_marker, output)
        self.assertIn("MISSING", output)
        self.assertIn("OTHER", output)


if __name__ == "__main__":
    unittest.main()
