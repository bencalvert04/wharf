#!/usr/bin/env python3
"""Write a weekly ship-notes draft locally. There is no share or publish path."""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

FORBIDDEN_FLAGS = {"--publish", "--share", "--send", "--post", "--merge", "--ready"}
MAX_INPUT = 65536
TOP_KEYS = {"week_ending", "shipped", "behind_the_scenes", "not_shipped", "approval"}
SHIPPED_KEYS = {"change", "page", "pr", "deployment", "sha", "verified_utc", "live_check"}
BEHIND_KEYS = {"change", "verification"}
FOLLOW_KEYS = {"item", "owner"}
APPROVAL_KEYS = {"reviewer", "destination", "utc"}
PAGE_URL = re.compile(
    r"https://(?:wharfmeetings\.com|wharf-delta\.vercel\.app)(?:/[A-Za-z0-9._~/-]*)?\Z"
)
PR_URL = re.compile(r"https://github\.com/bencalvert04/wharf/pull/[1-9][0-9]{0,8}\Z")
DEPLOYMENT_URL = re.compile(r"https://vercel\.com/[A-Za-z0-9._~/-]*\Z")
# Vercel GitHub integration: https://vercel.com/<team>/<project>/<deployment-id>
GITHUB_DEPLOYMENT_URL = re.compile(r"https://vercel\.com/wharf1/wharf/[A-Za-z0-9._~-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
SECRET = re.compile(
    r"(ghp_|github_pat_|sk-|xox[baprs]-|AKIA|hooks\.slack|BEGIN [A-Z ]*PRIVATE KEY)",
    re.I,
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plain(value, limit, label):
    require(isinstance(value, str), f"{label} must be text")
    require(value == value.strip() and 1 <= len(value) <= limit, f"{label} is blank, padded, or too long")
    require(all(32 <= ord(char) < 127 for char in value), f"{label} must be plain text")
    require(SECRET.search(value) is None, f"{label} looks like a credential")
    return value


def calendar_date(value):
    text = plain(value, 10, "Week ending")
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as error:
        raise ValueError("Week ending must be YYYY-MM-DD") from error
    return text


def utc_time(value, label):
    text = plain(value, 20, label)
    try:
        datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise ValueError(f"{label} must be a UTC timestamp like 2026-12-04T12:00:00Z") from error
    return text


def production_url(value, pattern, label):
    text = plain(value, 200, label)
    lowered = text.lower()
    require("staging" not in lowered and "preview" not in lowered, f"{label} must be production evidence")
    require(".." not in text, f"{label} cannot contain '..'")
    require(pattern.fullmatch(text) is not None, f"{label} is not an allowed production link")
    return text


def bullets(label, items, empty):
    if not items:
        return f"- **{label}:** {empty}"
    if len(items) == 1:
        return f"- **{label}:** {items[0]}"
    lines = "\n".join(f"  - {item}" for item in items)
    return f"- **{label}:**\n{lines}"


def as_objects(value, label):
    require(isinstance(value, list) and len(value) <= 20, f"{label} must be a list of at most 20")
    return value


def shipped_line(item, index):
    require(isinstance(item, dict) and set(item) == SHIPPED_KEYS,
            f"Shipped item {index} must include only the production evidence fields")
    change = plain(item["change"], 200, f"Shipped item {index} change")
    page = production_url(item["page"], PAGE_URL, f"Shipped item {index} live page")
    pr = production_url(item["pr"], PR_URL, f"Shipped item {index} PR")
    deployment = production_url(item["deployment"], DEPLOYMENT_URL, f"Shipped item {index} deployment")
    require("/wharf/" in deployment or deployment.endswith("/wharf"),
            f"Shipped item {index} deployment must be the wharf production project")
    # Shape only. This does not prove a Production target or the live SHA.
    require("/deployments/" in deployment or GITHUB_DEPLOYMENT_URL.fullmatch(deployment) is not None,
            f"Shipped item {index} deployment must be a /deployments/ link or "
            "https://vercel.com/wharf1/wharf/<deployment-id>")
    sha = plain(item["sha"], 40, f"Shipped item {index} SHA")
    require(SHA.fullmatch(sha) is not None, f"Shipped item {index} needs a 40-character lowercase SHA")
    verified = utc_time(item["verified_utc"], f"Shipped item {index} verified UTC time")
    live_check = plain(item["live_check"], 200, f"Shipped item {index} live check")
    return (
        f"{change}. Live page: {page}. PR: {pr}. Deployment: {deployment}. "
        f"SHA: {sha}. Verified UTC: {verified}. Live check: {live_check}."
    )


def approval_line(value):
    if value is None:
        return "Pending. Do not publish without approval."
    require(isinstance(value, dict) and set(value) == APPROVAL_KEYS,
            "Approval needs reviewer, destination, and utc, or null")
    reviewer = plain(value["reviewer"], 40, "Reviewer")
    require(reviewer in {"Ben", "Ray"}, "Ben or Ray records approval")
    destination = plain(value["destination"], 80, "Destination")
    lowered = destination.lower()
    require("http" not in lowered and "www." not in lowered and "@" not in destination,
            "Record a destination name, not a link or inbox")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ,.'()/-]*", destination) is not None,
            "Destination has unsupported characters")
    when = utc_time(value["utc"], "Approval time")
    return f"{reviewer} approved this text for {destination} at {when}. This command did not share it."


def render_draft(data):
    require(isinstance(data, dict) and set(data) == TOP_KEYS, "Unexpected ship-notes field")
    week = calendar_date(data["week_ending"])
    shipped = [
        shipped_line(item, index)
        for index, item in enumerate(as_objects(data["shipped"], "Shipped"), start=1)
    ]
    behind = []
    for index, item in enumerate(as_objects(data["behind_the_scenes"], "Behind the scenes"), start=1):
        require(isinstance(item, dict) and set(item) == BEHIND_KEYS,
                f"Behind the scenes item {index} must include change and verification")
        change = plain(item["change"], 200, f"Behind the scenes item {index} change")
        verification = plain(item["verification"], 200, f"Behind the scenes item {index} verification")
        behind.append(f"{change}. Verification: {verification}.")
    follow_ups = []
    for index, item in enumerate(as_objects(data["not_shipped"], "Not shipped"), start=1):
        require(isinstance(item, dict) and set(item) == FOLLOW_KEYS,
                f"Not shipped item {index} must include item and owner")
        note = plain(item["item"], 200, f"Not shipped item {index}")
        owner = plain(item["owner"], 40, f"Not shipped item {index} owner")
        follow_ups.append(f"{note}. Owner: {owner}.")
    parts = [
        "# Weekly Wharf ship notes",
        "",
        "Draft only. This command did not share the note.",
        "",
        f"- **Week ending:** {week}",
        bullets("Shipped", shipped, "Nothing customer-facing shipped."),
        bullets("Behind the scenes", behind, "None."),
        bullets("Not shipped / follow-ups", follow_ups, "None."),
        f"- **Approval (internal only):** {approval_line(data['approval'])}",
    ]
    return "\n".join(parts) + "\n"


def refuse_external(argv):
    for arg in argv:
        if arg.split("=", 1)[0] in FORBIDDEN_FLAGS:
            return True
    return False


def main():
    if refuse_external(sys.argv[1:]):
        sys.stderr.write(
            "Refusing to share. Ship notes stay a local draft; a person shares the approved text.\n"
        )
        raise SystemExit(2)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.dry_run:
        parser.exit(2, "Pass --dry-run. This command only writes a local draft.\n")
    try:
        blob = args.input.read_bytes()
        require(len(blob) <= MAX_INPUT, "Input is too large")
        note = render_draft(json.loads(blob.decode()))
        if args.out is not None:
            args.out.write_text(note)
        sys.stdout.write(note)
    except (ValueError, OSError, UnicodeError, json.JSONDecodeError) as error:
        parser.exit(1, f"Ship notes stopped: {error}\n")


if __name__ == "__main__":
    main()
