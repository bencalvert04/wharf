import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatch import REPO, check, validate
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

    def publish_with_stubs(self, task, diff, confirm="publish-draft"):
        from publish import git as real_git

        self.git_calls = []
        self.gh_calls = []
        self.commands = []
        real_run = subprocess.run

        def spy_run(argv, *args, **kwargs):
            command = argv if isinstance(argv, (list, tuple)) else [argv]
            self.commands.append(tuple(str(part) for part in command))
            return real_run(argv, *args, **kwargs)

        def intercept(repo, *args, **kwargs):
            self.git_calls.append(args)
            if args[0] in ("ls-remote", "push"):
                return b""
            return real_git(repo, *args, **kwargs)

        def fake_gh(*args):
            self.gh_calls.append(args)
            if len(args) >= 2 and args[0] == "api" and "/issues/" in args[1]:
                return json.dumps(self.issue)
            if len(args) >= 2 and args[0] == "api" and args[1].endswith("/git/ref/heads/main"):
                return self.base
            if args[:2] == ("pr", "create"):
                return "https://example.invalid/draft"
            raise AssertionError(f"unexpected gh call: {args}")

        with patch("subprocess.run", side_effect=spy_run), patch(
            "publish.gh", side_effect=fake_gh,
        ), patch(
            "publish.git", side_effect=intercept,
        ), patch(
            "publish.git_text",
            side_effect=lambda repo, *args: intercept(repo, *args).decode().strip(),
        ), patch("builtins.input", return_value=confirm), patch("builtins.print"):
            return publish(self.repo, task, diff)

    def _ran_test_or_merge(self):
        blocked = {"merge", "npm", "pnpm", "yarn", "npx", "vitest", "pytest", "unittest"}
        return any(part in blocked or part.endswith("/npm") for command in self.commands for part in command)

    def assert_remote_untouched(self):
        self.assertFalse(any(args[0] in ("commit", "push", "merge") for args in self.git_calls))
        self.assertFalse(any(args[0] == "pr" or "merge" in args or "ready" in args
                             for args in self.gh_calls))
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").decode().strip(), self.base)
        self.assertFalse(self._ran_test_or_merge())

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

    def test_publisher_rejects_patch_that_does_not_apply_to_pinned_base(self):
        task = self.validate()
        pinned = self.base
        (self.repo / "docs/slack.md").write_text("# Slack\n\nAlready changed.\n")
        git(self.repo, "add", "docs/slack.md")
        git(self.repo, "commit", "-qm", "diverge")
        diverged = git(self.repo, "rev-parse", "HEAD").decode().strip()
        patch = self.make_patch("docs/slack.md", "# Slack\n\nAlready changed.\n\nWorker edit.\n")
        # The same bytes apply on the diverged commit, so rejection is the pin, not a corrupt diff.
        evidence = check(self.repo, {**task, "base": diverged}, patch)
        self.assertEqual(evidence["base"], diverged)
        git(self.repo, "reset", "--hard", pinned)
        with self.assertRaisesRegex(ValueError, "git apply failed"):
            self.publish_with_stubs(task, patch, confirm="no")
        self.assert_remote_untouched()

    def test_publisher_rejects_patch_outside_allowed_files(self):
        (self.repo / "docs/other.md").write_text("# Other\n")
        git(self.repo, "add", "docs/other.md")
        git(self.repo, "commit", "-qm", "add other")
        self.base = git(self.repo, "rev-parse", "HEAD").decode().strip()
        task = self.validate()
        self.assertEqual(task["paths"], ["docs/slack.md"])

        outside = self.make_patch("docs/other.md", "# Other\n\nOutside the issue list.\n")
        with self.assertRaisesRegex(ValueError, "Unexpected, binary, or renamed"):
            self.publish_with_stubs(task, outside, confirm="no")
        self.assert_remote_untouched()

        (self.repo / "docs/slack.md").write_text("# Slack\n\nInside the issue list.\n")
        (self.repo / "docs/other.md").write_text("# Other\n\nOutside the issue list.\n")
        combined = git(self.repo, "diff", "--binary")
        git(self.repo, "restore", ".")
        with self.assertRaisesRegex(ValueError, "Unexpected, binary, or renamed"):
            self.publish_with_stubs(task, combined, confirm="no")
        self.assert_remote_untouched()

    def test_publisher_opens_draft_only_and_leaves_merge_to_ci(self):
        changes = self.make_patch("docs/slack.md", "# Corrected docs\n")
        task = self.validate()
        branch = f"factory/issue-63-{self.base[:12]}"
        self.assertEqual(self.publish_with_stubs(task, changes), "https://example.invalid/draft")

        api_calls = [call for call in self.gh_calls if call[0] == "api"]
        self.assertEqual(api_calls, [
            ("api", f"repos/{REPO}/issues/63"),
            ("api", f"repos/{REPO}/git/ref/heads/main", "--jq", ".object.sha"),
            ("api", f"repos/{REPO}/git/ref/heads/main", "--jq", ".object.sha"),
        ])
        pr_calls = [call for call in self.gh_calls if call[0] == "pr"]
        self.assertEqual(len(pr_calls), 1)
        create = pr_calls[0]
        self.assertEqual(create[:8], (
            "pr", "create", "--repo", REPO, "--base", "main", "--head", branch,
        ))
        self.assertEqual(create[8], "--draft")
        self.assertNotIn("ready", create)
        self.assertNotIn("merge", create)
        self.assertNotIn("--ready", create)
        body = create[create.index("--body") + 1]
        self.assertIn("Check Wharf CI is pending; human review and merge are required.", body)
        self.assertTrue(all(call[0] in ("api", "pr") for call in self.gh_calls))
        for token in ("merge", "ready", "npm", "pnpm", "yarn", "npx", "vitest", "pytest", "unittest"):
            self.assertFalse(any(token in call for call in self.gh_calls))
        self.assertTrue(all(
            call[0] in ("ls-remote", "diff", "commit", "rev-parse", "push") for call in self.git_calls
        ))
        pushes = [call for call in self.git_calls if call[0] == "push"]
        self.assertEqual(len(pushes), 1)
        head = git(self.repo, "rev-parse", "HEAD").decode().strip()
        self.assertEqual(pushes[0][-1], f"{head}:refs/heads/{branch}")
        self.assertNotIn("refs/heads/main", pushes[0][-1])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD^").decode().strip(), self.base)
        self.assertFalse(self._ran_test_or_merge())


if __name__ == "__main__":
    unittest.main()
