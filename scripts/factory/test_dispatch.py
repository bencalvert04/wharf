import json
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatch import (
    REPO, approve_launch, check, publish_reserved, reconcile, reservation_path, validate,
)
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

    def fresh_state(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def preflight(self, **overrides):
        report = {
            "source": "launcher", "session_id": "bc-current-session", "source_sha": self.base,
            "source_snapshot": "snap-factory-pilot", "attached_repo": None, "integrations": [],
            "credentials": False, "repo_write": False, "deploy": False,
        }
        report.update(overrides)
        return report

    def approve(self, pulls=None, paths=("docs/slack.md",), attested=True, state=None, preflight=None,
                use_default_preflight=True, session="bc-current-session", verified=True):
        if state is None:
            state = self.fresh_state()
        if preflight is None and use_default_preflight:
            preflight = self.preflight(session_id=session)
        return approve_launch(
            self.issue, 63, self.base, list(paths), [] if pulls is None else list(pulls),
            attested, self.repo, preflight, state, session, verified,
        )

    def test_launch_reserves_one_patch_only_run(self):
        state = self.fresh_state()
        record = self.approve(state=state)
        self.assertEqual(record["returns"], ["patch"])
        self.assertEqual(record["paths"], ["docs/slack.md"])
        self.assertEqual(record["preflight"]["source"], "launcher")
        self.assertEqual(record["session_id"], "bc-current-session")
        self.assertEqual(record["preflight"]["source_sha"], self.base)
        self.assertIsNone(record["preflight"]["attached_repo"])
        self.assertEqual(record["preflight"]["integrations"], [])
        self.assertEqual(record["preflight"]["credentials"], False)
        self.assertEqual(record["preflight"]["repo_write"], False)
        self.assertEqual(record["preflight"]["deploy"], False)
        self.assertEqual(json.loads(reservation_path(state, 63).read_text())["session_id"],
                         "bc-current-session")
        self.assertRegex(record["attempt_id"], r"^[0-9a-f-]{36}$")
        reserved = json.loads(reservation_path(state, 63).read_text())
        self.assertEqual(reserved["attempt_id"], record["attempt_id"])
        self.assertEqual(reserved["status"], "reserved")
        with self.assertRaisesRegex(ValueError, "Active run reservation"):
            self.approve(state=state)
        with self.assertRaisesRegex(ValueError, "uncertain run stays reserved"):
            reconcile(state, 63, "uncertain", record["attempt_id"])
        self.assertTrue(reservation_path(state, 63).is_file())
        reconcile(state, 63, "cancelled", record["attempt_id"])
        self.assertFalse(reservation_path(state, 63).exists())
        again = self.approve(state=state)
        self.assertNotEqual(again["attempt_id"], record["attempt_id"])
        with self.assertRaisesRegex(ValueError, "top-level Markdown"):
            self.approve(paths=["docs/software-factory.md"], state=self.fresh_state())

    def test_preflight_fails_closed_without_reserving(self):
        state = self.fresh_state()
        secret = "super-secret-token"
        with self.assertRaisesRegex(ValueError, "Launcher preflight is missing"):
            self.approve(state=state, use_default_preflight=False)
        self.assertFalse(reservation_path(state, 63).exists())
        cases = (
            [],
            {"source": "local-checkout"},
            self.preflight(source="worker-session"),
            self.preflight(credentials="false"),
            self.preflight(credentials=True),
            self.preflight(repo_write=True),
            self.preflight(deploy=True),
            {**self.preflight(), "token": secret},
        )
        for report in cases:
            with self.assertRaisesRegex(ValueError, "do not launch") as raised:
                self.approve(state=state, preflight=report)
            self.assertNotIn(secret, str(raised.exception))
            self.assertFalse(reservation_path(state, 63).exists())

    def test_preflight_rejects_attached_repo(self):
        state = self.fresh_state()
        with self.assertRaisesRegex(ValueError, "attached GitHub repo"):
            self.approve(state=state, preflight=self.preflight(attached_repo="bencalvert04/wharf"))
        self.assertFalse(reservation_path(state, 63).exists())

    def test_preflight_rejects_enabled_integration(self):
        state = self.fresh_state()
        with self.assertRaisesRegex(ValueError, "enabled integration"):
            self.approve(state=state, preflight=self.preflight(integrations=["github"]))
        self.assertFalse(reservation_path(state, 63).exists())

    def test_preflight_rejects_wrong_session(self):
        state = self.fresh_state()
        with self.assertRaisesRegex(ValueError, "does not match the current session"):
            self.approve(state=state, session="bc-current-session",
                         preflight=self.preflight(session_id="bc-other-session"))
        self.assertFalse(reservation_path(state, 63).exists())

    def test_preflight_rejects_wrong_source_sha(self):
        state = self.fresh_state()
        with self.assertRaisesRegex(ValueError, "does not match the pinned base"):
            self.approve(state=state, preflight=self.preflight(source_sha="a" * 40))
        self.assertFalse(reservation_path(state, 63).exists())

    def test_preflight_accepts_verified_launcher_report(self):
        state = self.fresh_state()
        record = self.approve(state=state, verified=True)
        self.assertEqual(record["preflight"]["source"], "launcher")
        self.assertEqual(record["preflight"]["session_id"], "bc-current-session")
        self.assertEqual(record["preflight"]["source_sha"], self.base)
        self.assertIsNone(record["preflight"]["attached_repo"])
        self.assertEqual(record["preflight"]["integrations"], [])
        self.assertTrue(reservation_path(state, 63).is_file())

    def test_launch_refuses_open_pull_request_before_reserve(self):
        state = self.fresh_state()
        draft = {"number": 68, "state": "OPEN", "isDraft": True, "title": "docs (#63)",
                 "body": "Fixes #63\n", "headRefName": "cursor/docs-slack-demo-steps-8e9f"}
        with self.assertRaisesRegex(ValueError, "pull request #68"):
            self.approve(pulls=[draft], state=state)
        self.assertFalse(reservation_path(state, 63).exists())

    def test_concurrent_launch_check_reserves_exactly_one(self):
        state = self.fresh_state()
        barrier = threading.Barrier(8)
        outcomes = []
        lock = threading.Lock()

        def attempt():
            barrier.wait()
            try:
                self.approve(state=state)
                result = "ok"
            except ValueError as error:
                result = str(error)
            with lock:
                outcomes.append(result)

        threads = [threading.Thread(target=attempt) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(sum("Active run reservation" in item for item in outcomes), 7)
        names = sorted(path.name for path in state.iterdir() if path.name != ".lock")
        self.assertEqual(names, ["issue-63"])

    def test_stale_reconcile_leaves_the_newer_reservation(self):
        state = self.fresh_state()
        first = self.approve(state=state)
        reconcile(state, 63, "cancelled", first["attempt_id"])
        second = self.approve(state=state)
        before = reservation_path(state, 63).read_bytes()
        with self.assertRaisesRegex(ValueError, "nothing was changed"):
            reconcile(state, 63, "cancelled", first["attempt_id"])
        self.assertEqual(reservation_path(state, 63).read_bytes(), before)
        self.assertEqual(json.loads(before)["attempt_id"], second["attempt_id"])

    def test_stale_publish_leaves_the_newer_reservation(self):
        state = self.fresh_state()
        first = self.approve(state=state)
        reconcile(state, 63, "finished", first["attempt_id"])
        second = self.approve(state=state)
        before = reservation_path(state, 63).read_bytes()
        with patch("publish.publish") as ship:
            with self.assertRaisesRegex(ValueError, "nothing was changed"):
                publish_reserved(self.repo, first, b"unused\n", state, first["attempt_id"])
            ship.assert_not_called()
        self.assertEqual(reservation_path(state, 63).read_bytes(), before)
        self.assertEqual(json.loads(before)["attempt_id"], second["attempt_id"])

    def test_reserved_publish_reuses_publisher_validation(self):
        state = self.fresh_state()
        record = self.approve(state=state)
        outside = self.make_patch("package.json", "{\n}\n")
        from publish import git as real_git

        def intercept(repo, *args, **kwargs):
            if args[0] in ("ls-remote", "push"):
                return b""
            return real_git(repo, *args, **kwargs)

        with patch("publish.gh", side_effect=[json.dumps(self.issue), self.base]), patch(
            "publish.git", side_effect=intercept,
        ) as git_call, patch(
            "publish.git_text", side_effect=lambda repo, *args: intercept(repo, *args).decode().strip(),
        ), patch("builtins.input", return_value="no"), patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, "Unexpected, binary, or renamed"):
                publish_reserved(self.repo, record, outside, state, record["attempt_id"])
            self.assertFalse(any(call.args[1] == "push" for call in git_call.call_args_list))
        self.assertTrue(reservation_path(state, 63).is_file())
        self.assertEqual(git(self.repo, "status", "--porcelain"), b"")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").decode().strip(), self.base)

        good = self.make_patch("docs/slack.md", "# Corrected docs\n")
        with patch("publish.gh", side_effect=[
            json.dumps(self.issue), self.base, self.base, "https://example.invalid/draft",
        ]) as api, patch("publish.git", side_effect=intercept), patch(
            "publish.git_text", side_effect=lambda repo, *args: intercept(repo, *args).decode().strip(),
        ), patch("builtins.input", return_value="publish-draft"), patch("builtins.print"):
            self.assertEqual(
                publish_reserved(self.repo, record, good, state, record["attempt_id"]),
                "https://example.invalid/draft",
            )
            self.assertIn("--draft", api.call_args.args)
            self.assertNotIn("merge", api.call_args.args)
            self.assertNotIn("--ready", api.call_args.args)
        self.assertEqual(
            json.loads(reservation_path(state, 63).read_text())["attempt_id"], record["attempt_id"],
        )

    def test_launch_check_cli_reserves_before_writing_approval(self):
        state = self.fresh_state()
        root = Path(tempfile.mkdtemp())
        issue = root / "issue.json"
        pulls = root / "pulls.json"
        preflight = root / "preflight.json"
        out = root / "launch.json"
        issue.write_text(json.dumps(self.issue))
        pulls.write_text("[]")
        preflight.write_text(json.dumps(self.preflight()))
        script = Path(__file__).resolve().parent / "dispatch.py"
        command = [sys.executable, str(script), "launch-check", "--issue-json", str(issue),
                   "--issue", "63", "--base", self.base, "--paths", "docs/slack.md",
                   "--pulls-json", str(pulls), "--preflight", str(preflight),
                   "--session", "bc-current-session", "--state-dir", str(state),
                   "--redacted", "--verified", "--out", str(out)]
        done = subprocess.run(command, cwd=self.repo, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        record = json.loads(out.read_text())
        self.assertEqual(record["returns"], ["patch"])
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertTrue(reservation_path(state, 63).is_file())
        out.unlink()
        refused = subprocess.run(command, cwd=self.repo, capture_output=True, text=True, check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Active run reservation", refused.stderr)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
