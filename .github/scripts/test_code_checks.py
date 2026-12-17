"""Exercise the documentation-only classifier with real Git histories."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from code_checks import needs_checks


class CodeChecksTest(unittest.TestCase):
    """Verify that only known regular documentation edits skip code checks."""

    def setUp(self):
        """Create an isolated repository with documentation and code."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "CI test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / "README.md").write_text("original\n", encoding="utf-8")
        (self.root / "component.py").write_text("value = 1\n", encoding="utf-8")
        self.base = self.commit()

    def git(self, *args):
        """Run Git in the fixture repository."""
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self):
        """Record the fixture changes and return their commit ID."""
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def check(self, head, event="push", base=None):
        """Evaluate the fixture range from its initial commit by default."""
        return needs_checks(event, self.base if base is None else base, head, self.root)

    def test_docs_only(self):
        """Allow regular documentation additions and edits."""
        (self.root / "README.md").write_text("updated\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("guidelines\n", encoding="utf-8")
        self.assertFalse(self.check(self.commit()))

    def test_mixed_changes_across_commits(self):
        """Check the entire push, including code in earlier commits."""
        (self.root / "component.py").write_text("value = 2\n", encoding="utf-8")
        self.commit()
        (self.root / "README.md").write_text("updated\n", encoding="utf-8")
        self.assertTrue(self.check(self.commit()))

    def test_unknown_markdown(self):
        """Require checks for Markdown outside the explicit allowlist."""
        (self.root / "OTHER.md").write_text("new\n", encoding="utf-8")
        self.assertTrue(self.check(self.commit()))

    def test_deleted_document(self):
        """Require checks when a documentation input is removed."""
        (self.root / "README.md").unlink()
        self.assertTrue(self.check(self.commit()))

    def test_rename(self):
        """Require checks for a rename even between documentation files."""
        (self.root / "README.md").rename(self.root / "AGENTS.md")
        self.assertTrue(self.check(self.commit()))

    def test_symlink(self):
        """Require checks for a symlink at an otherwise allowed path."""
        (self.root / "AGENTS.md").symlink_to("component.py")
        self.assertTrue(self.check(self.commit()))

    def test_unknown_or_incomplete_range(self):
        """Require checks for empty, unknown, or unavailable ranges."""
        self.assertTrue(self.check(self.base))
        self.assertTrue(self.check(self.base, event="schedule"))
        self.assertTrue(self.check(self.base, base="0" * 40))
        self.assertTrue(self.check(self.base, base="1" * 40))
        self.assertTrue(self.check("not-a-commit"))

    def test_pr_merge_snapshot(self):
        """Compare the checked-out merge against the actual PR base."""
        self.git("switch", "-qc", "feature")
        (self.root / "AGENTS.md").write_text("guidelines\n", encoding="utf-8")
        self.commit()
        self.git("switch", "-q", "main")
        (self.root / "component.py").write_text("value = 2\n", encoding="utf-8")
        pr_base = self.commit()
        self.git("merge", "--no-ff", "-q", "--no-edit", "feature")
        merged = self.git("rev-parse", "HEAD")
        self.assertFalse(self.check(merged, event="pull_request", base=pr_base))
        self.assertTrue(self.check(merged, event="pull_request"))


if __name__ == "__main__":
    unittest.main()
