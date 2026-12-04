import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import os
import stat
import sys

from dispatch import approve_launch, check, validate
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

    def approve(self, pulls=None, markers=None, paths=None, attested=True, base=None, number=None):
        return approve_launch(
            self.issue, 63 if number is None else number, self.base if base is None else base,
            ["docs/slack.md"] if paths is None else list(paths),
            [] if pulls is None else list(pulls), [] if markers is None else list(markers),
            attested, self.repo,
        )

    def test_cursor_launch_record_denies_merge_deploy_and_secrets(self):
        os.environ["FACTORY_SECRET"] = "super-secret-value"
        self.addCleanup(os.environ.pop, "FACTORY_SECRET", None)
        record = self.approve(paths=["docs/software-factory.md", "scripts/factory/dispatch.py"])
        self.assertEqual(record["launch"], "one-cursor-worker")
        self.assertEqual(record["launcher"], "maintainer")
        self.assertEqual(record["plan"], "existing")
        self.assertEqual(record["returns"], ["branch", "draft-pr"])
        self.assertEqual(record["base"], self.base)
        self.assertEqual(record["paths"], ["docs/software-factory.md", "scripts/factory/dispatch.py"])
        self.assertEqual(record["body"], self.issue["body"])
        self.assertFalse(record["merge"])
        self.assertFalse(record["deploy"])
        self.assertFalse(record["secrets"])
        self.assertFalse(record["mark_ready"])
        encoded = json.dumps(record)
        self.assertNotIn("super-secret-value", encoded)
        self.assertNotIn("FACTORY_SECRET", encoded)
        with self.assertRaises(TypeError):
            approve_launch(self.issue, 63, self.base, ["docs/slack.md"], [], [], True, self.repo, merge=True)
        with self.assertRaisesRegex(ValueError, "top-level Markdown"):
            self.validate(["docs/software-factory.md"])

    def test_cursor_launch_refuses_duplicate_draft_or_marker(self):
        draft = {"number": 68, "state": "OPEN", "isDraft": True,
                 "title": "docs: clarify Slack demo booking steps (#63)",
                 "body": "Fixes #63\n", "headRefName": "cursor/docs-slack-demo-steps-8e9f"}
        with self.assertRaisesRegex(ValueError, "pull request #68 already references issue #63"):
            self.approve(pulls=[draft])
        ready = dict(draft, isDraft=False, body="https://github.com/bencalvert04/wharf/issues/63\n")
        with self.assertRaisesRegex(ValueError, "do not launch another worker"):
            self.approve(pulls=[ready])
        closed = dict(draft, state="closed")
        self.assertEqual(self.approve(pulls=[closed])["issue"], 63)
        unrelated = dict(draft, number=99, body="Fixes #630\n", title="other",
                         headRefName="cursor/other-work-aaaa")
        self.assertEqual(self.approve(pulls=[unrelated])["issue"], 63)
        publisher = {"number": 70, "state": "open", "title": "Docs", "body": "no hash ref",
                     "head": {"ref": f"factory/issue-63-{self.base[:12]}"}}
        with self.assertRaisesRegex(ValueError, "pull request #70"):
            self.approve(pulls=[publisher])
        other_branch = dict(publisher, head={"ref": f"factory/issue-630-{self.base[:12]}"})
        self.assertEqual(self.approve(pulls=[other_branch])["issue"], 63)
        with self.assertRaisesRegex(ValueError, "Active run marker"):
            self.approve(markers=[{"issue": 63, "status": "launched"}])
        with self.assertRaisesRegex(ValueError, "Active run marker"):
            self.approve(markers=[{"issue": 63, "status": "running"}])
        self.assertEqual(self.approve(markers=[{"issue": 99, "status": "launched"},
                                                {"issue": 63, "status": "cancelled"}])["issue"], 63)
        with self.assertRaisesRegex(ValueError, "pull request #68"):
            self.approve(pulls=[draft], markers=[{"issue": 63, "status": "cancelled"}])
        with self.assertRaisesRegex(ValueError, "Run marker status"):
            self.approve(markers=[{"issue": 63, "status": "paused"}])
        with self.assertRaisesRegex(ValueError, "checked-out base"):
            self.approve(base="a" * 40)
        with self.assertRaisesRegex(ValueError, "confirm redaction"):
            self.approve(attested=False)
        with self.assertRaisesRegex(ValueError, "relative allowed files"):
            self.approve(paths=["docs/../package.json", "/etc/passwd"])

    def test_launch_check_cli_writes_approval_only_when_clear(self):
        root = self.repo
        issue = root / "issue.json"
        pulls = root / "pulls.json"
        markers = root / "markers.json"
        out = root / "launch.json"
        issue.write_text(json.dumps(self.issue))
        pulls.write_text("[]")
        markers.write_text("[]")
        script = Path(__file__).resolve().parent / "dispatch.py"
        done = subprocess.run(
            [sys.executable, str(script), "launch-check", "--issue-json", str(issue), "--issue", "63",
             "--base", self.base, "--paths", "docs/slack.md,scripts/factory/dispatch.py",
             "--pulls-json", str(pulls), "--markers-json", str(markers), "--redacted", "--out", str(out)],
            cwd=root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        record = json.loads(out.read_text())
        self.assertEqual(record["paths"], ["docs/slack.md", "scripts/factory/dispatch.py"])
        self.assertFalse(record["merge"] or record["deploy"] or record["secrets"] or record["mark_ready"])
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        pulls.write_text(json.dumps([
            {"number": 68, "state": "open", "draft": True, "title": "draft", "body": "Refs #63\n",
             "headRefName": "cursor/docs-slack-demo-steps-8e9f"}
        ]))
        out.unlink()
        refused = subprocess.run(
            [sys.executable, str(script), "launch-check", "--issue-json", str(issue), "--issue", "63",
             "--base", self.base, "--paths", "docs/slack.md",
             "--pulls-json", str(pulls), "--markers-json", str(markers), "--redacted", "--out", str(out)],
            cwd=root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn("do not launch another worker", refused.stderr)
        self.assertFalse(out.exists())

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
