import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from status_report import render_report
import status_report

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "scripts/factory/fixtures/run-status-example.json"
SCRIPT = ROOT / "scripts/factory/status_report.py"
EXAMPLE = """# Factory run status

Local report. This command did not post it.

- **Issue:** https://github.com/bencalvert04/wharf/issues/71
- **Worker run:** none
- **Draft PR:** none
- **Checks:**
  - `npm test`: pending
  - `npm run typecheck`: pending
  - `npm run build`: pending
- **Blockers:** None
- **Cost:** not measured
"""


def base():
    return {
        "issue": "https://github.com/bencalvert04/wharf/issues/71",
        "worker_run": "none",
        "draft_pr": "none",
        "checks": [],
        "blockers": [],
    }


class StatusReportTest(unittest.TestCase):
    def test_example_fixture_matches_template_fields(self):
        report = render_report(json.loads(FIXTURE.read_text()))
        self.assertEqual(report, EXAMPLE)
        for label in ("Issue", "Worker run", "Draft PR", "Checks", "Blockers", "Cost"):
            self.assertIn(f"**{label}:**", report)
        self.assertIn("This command did not post it.", report)

    def test_cli_dry_output_matches_library_and_writes_a_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.md"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(FIXTURE), "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, EXAMPLE)
            self.assertEqual(out.read_text(), EXAMPLE)

    def test_omitted_cost_is_not_measured_and_results_are_listed(self):
        data = base()
        data["checks"] = [{"name": "npm test", "result": "pass", "detail": "docs only"}]
        data["blockers"] = ["Worker stopped before a draft."]
        data["worker_run"] = "https://cursor.com/agents/bc-factory-71"
        data["draft_pr"] = "none"
        report = render_report(data)
        self.assertIn("- **Cost:** not measured", report)
        self.assertIn("`npm test`: pass - docs only", report)
        self.assertIn("Worker stopped before a draft.", report)
        self.assertIn("https://cursor.com/agents/bc-factory-71", report)
        self.assertIn("- **Draft PR:** none", report)

    def test_measured_cost_and_actions_run_link(self):
        data = base()
        data["cost"] = "1200 tokens"
        data["worker_run"] = "https://github.com/bencalvert04/wharf/actions/runs/42"
        data["draft_pr"] = "https://github.com/bencalvert04/wharf/pull/68"
        report = render_report(data)
        self.assertIn("- **Cost:** 1200 tokens", report)
        self.assertIn("actions/runs/42", report)
        self.assertIn("/pull/68", report)
        data["cost"] = "$1.20 USD"
        self.assertIn("$1.20 USD", render_report(data))

    def test_rejects_bad_links_costs_and_extra_fields(self):
        cases = [
            ("issue", "https://github.com/other/wharf/issues/71", "issues/N"),
            ("issue", "https://github.com/bencalvert04/wharf/pull/71", "issues/N"),
            ("worker_run", "https://cursor.com/agents/bc-1?token=secret", "allowed https"),
            ("worker_run", "http://cursor.com/agents/bc-1", "allowed https"),
            ("draft_pr", "https://github.com/bencalvert04/wharf/issues/71", "allowed https"),
            ("cost", "about a dollar", "not measured"),
            ("cost", "ghp_exampletoken", "credential"),
        ]
        for key, value, message in cases:
            data = base()
            data[key] = value
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, message):
                    render_report(data)
        data = base()
        data["publish"] = True
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            render_report(data)
        data = base()
        data["checks"] = [{"name": "npm test", "result": "passed"}]
        with self.assertRaisesRegex(ValueError, "pass, fail, pending, or skipped"):
            render_report(data)
        data = base()
        data["blockers"] = ["token ghp_abcdefghijklmnop"]
        with self.assertRaisesRegex(ValueError, "credential"):
            render_report(data)

    def test_refuses_post_flags_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.md"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(FIXTURE), "--publish", "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("stays local", completed.stderr)
            self.assertFalse(out.exists())
            self.assertEqual(completed.stdout, "")

    def test_template_and_runbook_cover_the_report(self):
        template = (ROOT / "docs/run-status-report.md").read_text()
        runbook = (ROOT / "docs/software-factory.md").read_text()
        for label in ("Issue", "Worker run", "Draft PR", "Checks", "Blockers", "Cost"):
            self.assertIn(label, template)
        self.assertIn("status_report.py", template)
        self.assertEqual(runbook.count("Retry and stop"), 1)
        self.assertIn("### Retry and stop", runbook)
        self.assertIn("run-status-report.md", runbook)
        self.assertIn("factory/issue-*", runbook)
        self.assertIn("launch-check", runbook)
        self.assertIn("reconcile", runbook)
        self.assertIn("attempt_id", runbook)
        self.assertIn("returns only a patch", runbook)
        source = SCRIPT.read_text()
        for token in ("urllib", "requests", "socket", "subprocess", "smtplib", "http.client"):
            self.assertNotIn(token, source)
        self.assertFalse(hasattr(status_report, "publish"))
        self.assertFalse(hasattr(status_report, "share"))

    def test_documented_commands_match_factory_scripts(self):
        docs = "\n".join(
            path.read_text()
            for path in (ROOT / "docs/software-factory.md", ROOT / "docs/weekly-ship-notes.md")
        )
        collapsed = re.sub(r"\\\n[ \t]*", " ", docs)
        commands = []
        for line in collapsed.splitlines():
            match = re.search(r"python3 (scripts/factory/[A-Za-z0-9_]+\.py)(.*)$", line)
            if not match:
                continue
            script, rest = match.group(1), match.group(2).strip().strip("`")
            sub = ""
            if rest and not rest.startswith("--"):
                sub, _, rest = rest.partition(" ")
            flags = re.findall(r"--[A-Za-z0-9-]+", rest)
            commands.append((script, sub, flags))
        names = {(script, sub) for script, sub, _ in commands}
        self.assertIn(("scripts/factory/dispatch.py", "launch-check"), names)
        self.assertIn(("scripts/factory/dispatch.py", "publish"), names)
        self.assertIn(("scripts/factory/dispatch.py", "reconcile"), names)
        self.assertIn(("scripts/factory/publish.py", ""), names)
        self.assertIn(("scripts/factory/ship_notes.py", ""), names)
        self.assertIn(("scripts/factory/status_report.py", ""), names)
        for script, sub, flags in commands:
            with self.subTest(script=script, sub=sub):
                if sub in {"publish", "reconcile"}:
                    self.assertIn("--attempt", flags)
                argv = [sys.executable, str(ROOT / script)]
                if sub:
                    argv.append(sub)
                for flag in flags:
                    argv.append(flag)
                    if flag not in {"--dry-run", "--redacted", "--verified"}:
                        argv.append("dummy")
                completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, check=False)
                self.assertNotIn("unrecognized arguments", completed.stderr)
                self.assertNotIn("the following arguments are required", completed.stderr)


if __name__ == "__main__":
    unittest.main()
