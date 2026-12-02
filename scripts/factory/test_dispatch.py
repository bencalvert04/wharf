import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatch import check, validate
from publish import publish


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args])


class FactoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Fixture")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        (self.repo / "docs").mkdir()
        (self.repo / "docs/slack.md").write_text("# Slack\n")
        (self.repo / "package.json").write_text("{}\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD").decode().strip()
        self.issue = {"number": 63, "state": "open", "title": "Clarify docs",
                      "body": "## Acceptance criteria\n- Document group DMs.\n",
                      "labels": [{"name": "factory-ready"}]}

    def validate(self, paths=("docs/slack.md",), redacted=True):
        return validate(self.issue, 63, self.base, paths, redacted)

    def make_patch(self, path, contents):
        (self.repo / path).write_text(contents)
        patch = git(self.repo, "diff", "--binary")
        git(self.repo, "restore", ".")
        return patch

    def test_real_diff_at_exact_base(self):
        patch = self.make_patch("docs/slack.md", "# Slack\n\nUse group DMs.\n")
        evidence = check(self.repo, self.validate(), patch)
        self.assertEqual(evidence["paths"], ["docs/slack.md"])
        self.assertEqual(evidence["hosted_ci"], "pending")
        self.assertIn(b"Use group DMs.", git(self.repo, "diff", "--cached"))

    def test_scope_and_binary_rejected(self):
        for patch in (self.make_patch("package.json", "{\n}\n"),
                      self.make_patch("docs/slack.md", "a\0b\n")):
            with self.assertRaisesRegex(ValueError, "Unexpected, binary, or renamed"):
                check(self.repo, self.validate(), patch)
            self.assertEqual(git(self.repo, "status", "--porcelain"), b"")

    def test_mode_changes_rejected(self):
        (self.repo / "docs/slack.md").chmod(0o755)
        patch = git(self.repo, "diff")
        (self.repo / "docs/slack.md").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "regular-file modes"):
            check(self.repo, self.validate(), patch)

    def test_dirty_checkout_and_stale_base_rejected(self):
        task = self.validate()
        patch = self.make_patch("docs/slack.md", "# Changed\n")
        (self.repo / "junk").write_text("junk")
        with self.assertRaisesRegex(ValueError, "not clean"):
            check(self.repo, task, patch)
        (self.repo / "junk").unlink()
        git(self.repo, "commit", "--allow-empty", "-qm", "advance")
        with self.assertRaisesRegex(ValueError, "exact task base"):
            check(self.repo, task, patch)

    def test_requires_maintainer_redaction_and_label(self):
        with self.assertRaisesRegex(ValueError, "confirm redaction"):
            self.validate(redacted=False)
        self.issue["labels"] = []
        with self.assertRaisesRegex(ValueError, "factory-ready"):
            self.validate()

    def test_requires_testable_section_and_restricts_paths(self):
        for path in ("docs/software-factory.md", "docs/../package.json", ".github/workflows/check.yml"):
            with self.assertRaisesRegex(ValueError, "top-level Markdown"):
                self.validate([path])
        self.issue["body"] = "## Acceptance criteria\n\n## Other\n- not acceptance\n"
        with self.assertRaisesRegex(ValueError, "Acceptance criteria"):
            self.validate()

    def test_requires_open_issue_not_pr(self):
        self.issue["pull_request"] = {}
        with self.assertRaisesRegex(ValueError, "open issue"):
            self.validate()

    def test_publisher_refuses_stale_issue_without_push(self):
        task = self.validate()
        self.issue["state"] = "closed"
        with patch("publish.gh", return_value=json.dumps(self.issue)) as api:
            with self.assertRaisesRegex(ValueError, "open issue"):
                publish(self.repo, task, b"not a patch")
            self.assertEqual(api.call_count, 1)

    def test_publisher_uses_new_branch_and_draft_only(self):
        changes = self.make_patch("docs/slack.md", "# Corrected docs\n")
        task = self.validate()
        from publish import git as real_git

        def intercept(repo, *args, **kwargs):
            if args[0] in ("ls-remote", "push"):
                return b""
            return real_git(repo, *args, **kwargs)

        with patch("publish.gh", side_effect=[
            json.dumps(self.issue), self.base, self.base, "https://example.invalid/draft",
        ]) as api, patch("publish.git", side_effect=intercept) as git_call, patch(
            "publish.git_text", side_effect=lambda repo, *args: intercept(repo, *args).decode().strip(),
        ), patch("builtins.input", return_value="publish-draft"), patch("builtins.print"):
            self.assertEqual(publish(self.repo, task, changes), "https://example.invalid/draft")
            self.assertIn("--draft", api.call_args.args)
            self.assertNotIn("merge", api.call_args.args)
            pushed = git_call.call_args.args
            self.assertEqual(pushed[1], "push")
            self.assertTrue(pushed[-1].endswith(f":refs/heads/factory/issue-63-{self.base[:12]}"))


if __name__ == "__main__":
    unittest.main()
