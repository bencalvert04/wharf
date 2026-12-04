import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ship_notes import render_draft
import ship_notes

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "scripts/factory/fixtures/ship-notes-first-run.json"
SCRIPT = ROOT / "scripts/factory/ship_notes.py"
SHA = "0123456789abcdef0123456789abcdef01234567"
FIRST_RUN = """# Weekly Wharf ship notes

Draft only. This command did not share the note.

- **Week ending:** 2026-12-04
- **Shipped:** Nothing customer-facing shipped.
- **Behind the scenes:** Factory run status template and ship-notes dry run. Verification: python3 -m unittest discover -s scripts/factory -v.
- **Not shipped / follow-ups:** No customer-facing production change in this fixture. Owner: Ben.
- **Approval (internal only):** Pending. Do not publish without approval.
"""


def shipped_item(**overrides):
    item = {
        "change": "Guest availability refresh",
        "page": "https://wharfmeetings.com/",
        "pr": "https://github.com/bencalvert04/wharf/pull/61",
        "deployment": "https://vercel.com/example/wharf/deployments/dpl_synthetic",
        "sha": SHA,
        "verified_utc": "2026-12-01T18:00:00Z",
        "live_check": "Homepage shows the refreshed control",
    }
    item.update(overrides)
    return item


def week(**overrides):
    data = {
        "week_ending": "2026-12-04",
        "shipped": [],
        "behind_the_scenes": [],
        "not_shipped": [],
        "approval": None,
    }
    data.update(overrides)
    return data


class ShipNotesTest(unittest.TestCase):
    def test_first_run_fixture_is_a_pending_draft(self):
        note = render_draft(json.loads(FIXTURE.read_text()))
        self.assertEqual(note, FIRST_RUN)
        self.assertIn("Nothing customer-facing shipped.", note)
        self.assertIn("Pending. Do not publish without approval.", note)
        self.assertIn("Draft only. This command did not share the note.", note)

    def test_cli_dry_run_matches_library_and_does_not_share(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "note.md"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(FIXTURE), "--dry-run", "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, FIRST_RUN)
            self.assertEqual(out.read_text(), FIRST_RUN)
            self.assertNotIn("published", completed.stdout.lower())

    def test_dry_run_is_required_and_share_flags_write_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "note.md"
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", str(FIXTURE), "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(missing.returncode, 2)
            self.assertIn("Pass --dry-run", missing.stderr)
            self.assertFalse(out.exists())
            refused = subprocess.run(
                [sys.executable, str(SCRIPT), "--publish", "--dry-run", "--input", str(FIXTURE), "--out", str(out)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(refused.returncode, 2)
            self.assertIn("local draft", refused.stderr)
            self.assertEqual(refused.stdout, "")
            self.assertFalse(out.exists())

    def test_shipped_item_keeps_evidence_out_of_internal_notes(self):
        data = week(
            shipped=[shipped_item()],
            behind_the_scenes=[{"change": "INTERNAL-ONLY factory docs", "verification": "unit tests"}],
        )
        note = render_draft(data)
        shipped_at = note.index("**Shipped:**")
        behind_at = note.index("**Behind the scenes:**")
        shipped_block = note[shipped_at:behind_at]
        self.assertIn("Guest availability refresh", shipped_block)
        self.assertIn(SHA, shipped_block)
        self.assertIn("https://wharfmeetings.com/", shipped_block)
        self.assertIn("https://vercel.com/example/wharf/deployments/dpl_synthetic", shipped_block)
        self.assertIn("2026-12-01T18:00:00Z", shipped_block)
        self.assertNotIn("Nothing customer-facing shipped.", shipped_block)
        self.assertNotIn("INTERNAL-ONLY", shipped_block)
        self.assertIn("INTERNAL-ONLY factory docs", note[behind_at:])
        alias = week(shipped=[shipped_item(page="https://wharf-delta.vercel.app")])
        self.assertIn("https://wharf-delta.vercel.app", render_draft(alias))
        github = week(shipped=[shipped_item(
            deployment="https://vercel.com/wharf1/wharf/dpl_synthetic",
        )])
        self.assertIn("https://vercel.com/wharf1/wharf/dpl_synthetic", render_draft(github))

    def test_refuses_unverifiable_or_non_production_shipped_entries(self):
        rejected = [
            shipped_item(page="https://wharfmeetings.com/staging"),
            shipped_item(page="https://preview.wharfmeetings.com"),
            shipped_item(page="https://wharf-git-branch.vercel.app"),
            shipped_item(deployment="https://vercel.com/example/other/deployments/dpl_synthetic"),
            shipped_item(deployment="https://vercel.com/example/wharf-staging/deployments/dpl_synthetic"),
            shipped_item(deployment="https://vercel.com/example/wharf"),
            shipped_item(deployment="https://vercel.com/wharf1/wharf"),
            shipped_item(deployment="https://vercel.com/other/wharf/dpl_synthetic"),
            shipped_item(page="https://wharfmeetings.com/../admin"),
            shipped_item(sha="ABC"),
            shipped_item(verified_utc="2026-12-01"),
            shipped_item(pr="https://github.com/bencalvert04/wharf/issues/61"),
        ]
        for item in rejected:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    render_draft(week(shipped=[item]))
        missing = shipped_item()
        del missing["sha"]
        with self.assertRaisesRegex(ValueError, "production evidence"):
            render_draft(week(shipped=[missing]))

    def test_approval_is_recorded_and_still_not_shared(self):
        note = render_draft(week(approval={
            "reviewer": "Ray",
            "destination": "founders notes",
            "utc": "2026-12-04T12:00:00Z",
        }))
        self.assertIn(
            "Ray approved this text for founders notes at 2026-12-04T12:00:00Z. "
            "This command did not share it.",
            note,
        )
        with self.assertRaisesRegex(ValueError, "Ben or Ray"):
            render_draft(week(approval={"reviewer": "Sam", "destination": "notes", "utc": "2026-12-04T12:00:00Z"}))
        with self.assertRaisesRegex(ValueError, "destination name"):
            render_draft(week(approval={
                "reviewer": "Ben",
                "destination": "https://example.com/notes",
                "utc": "2026-12-04T12:00:00Z",
            }))

    def test_runbook_and_module_have_no_share_path(self):
        doc = (ROOT / "docs/weekly-ship-notes.md").read_text()
        self.assertIn("--dry-run", doc)
        self.assertIn("ship_notes.py", doc)
        self.assertIn("Do not publish without approval.", doc)
        self.assertIn("does not prove the deployment's Production target or its live SHA", doc)
        source = SCRIPT.read_text()
        for token in ("urllib", "requests", "socket", "subprocess", "smtplib", "http.client"):
            self.assertNotIn(token, source)
        self.assertFalse(hasattr(ship_notes, "publish"))
        self.assertFalse(hasattr(ship_notes, "share"))
        data = json.loads(FIXTURE.read_text())
        data["send"] = True
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            render_draft(data)


if __name__ == "__main__":
    unittest.main()
