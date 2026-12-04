#!/usr/bin/env python3
"""Trusted foreman for Wharf's factory pilot.

``validate`` / ``check`` cover the docs-only patch path. ``launch-check`` decides
whether one Cursor worker may start. It never launches, merges, or deploys.
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

REPO = "bencalvert04/wharf"
SHA = re.compile(r"[0-9a-f]{40}")
DOC = re.compile(r"docs/[A-Za-z0-9][A-Za-z0-9_-]*\.md")
BLOCK = {"docs/software-factory.md", "docs/weekly-ship-notes.md"}
MAX_PATCH = 65536
FILE = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/-]*")
MARKER_STATUS = {"launched", "running", "cancelled", "finished"}
ACTIVE_MARKER = {"launched", "running"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(repo, *args, data=None):
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
        input=data, capture_output=True, check=False,
    )
    require(result.returncode == 0, f"git {args[0]} failed; inspect the checkout and patch")
    return result.stdout


def git_text(repo, *args):
    return git(repo, *args).decode().strip()


def validate(issue, number, base, paths, attested):
    require(type(number) is int and 0 < number < 10**9, "Use one positive issue number")
    require(attested is True, "A maintainer must confirm redaction and scope")
    require(isinstance(base, str) and SHA.fullmatch(base), "Expected an exact base SHA")
    require(issue.get("number") == number and issue.get("state") == "open"
            and "pull_request" not in issue, "Expected the selected open issue, not a PR")
    require(any(label.get("name") == "factory-ready" for label in issue.get("labels", [])),
            "Issue must have the factory-ready label")
    require(1 <= len(paths) <= 3 and len(set(paths)) == len(paths)
            and all(isinstance(p, str) and DOC.fullmatch(p) and p not in BLOCK for p in paths),
            "Select one to three existing top-level Markdown docs outside factory policy")
    title, body = issue.get("title") or "", issue.get("body") or ""
    require(0 < len(title) <= 160 and 0 < len(body) <= 6000, "Use a short redacted issue")
    section = re.search(r"^## Acceptance criteria[ \t]*\n([\s\S]*?)(?=^## |\Z)", body, re.M | re.I)
    require(section and re.search(r"^[ \t]*[-*][ \t]+\S", section[1], re.M),
            "Add at least one bullet under '## Acceptance criteria'")
    return {
        "version": 1, "repository": REPO, "issue": number, "base": base,
        "paths": sorted(paths), "title": title, "body": body,
    }


def check(repo, task, patch):
    number = task.get("issue")
    require(task.get("version") == 1 and task.get("repository") == REPO
            and type(number) is int and 0 < number < 10**9, "Invalid task contract")
    base, paths = task.get("base"), task.get("paths")
    require(isinstance(base, str) and SHA.fullmatch(base), "Invalid task base")
    require(isinstance(paths, list) and 1 <= len(paths) <= 3
            and all(isinstance(p, str) and DOC.fullmatch(p) and p not in BLOCK for p in paths),
            "Invalid file scope")
    require(git_text(repo, "rev-parse", "HEAD") == base, "Checkout the exact task base")
    require(not git_text(repo, "status", "--porcelain", "--untracked-files=all"), "Checkout is not clean")
    require(0 < len(patch) <= MAX_PATCH
            and not any(b < 32 and b not in (9, 10, 13) or b == 127 for b in patch),
            "Malformed or oversized patch")

    # Restrict paths BEFORE applying, then independently check the staged Git diff.
    rows = git(repo, "apply", "--numstat", "-z", "-", data=patch).split(b"\0")
    require(rows.pop() == b"" and rows, "Patch has no changes")
    seen = set()
    for row in rows:
        parts = row.decode().split("\t", 2)
        require(len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit()
                and parts[2] in paths and parts[2] not in seen, "Unexpected, binary, or renamed path")
        seen.add(parts[2])
    git(repo, "apply", "--check", "--index", "--whitespace=error-all", "-", data=patch)
    git(repo, "apply", "--index", "--whitespace=error-all", "-", data=patch)
    changed = git(repo, "diff", "--cached", "--name-status", "-z", "--no-renames", base).split(b"\0")
    changed.pop()
    require(len(changed) == 2 * len(seen), "Unexpected staged diff")
    for status, path in zip(changed[::2], changed[1::2]):
        require(status == b"M" and path.decode() in seen, "Only existing documents may be modified")
    for path in seen:
        before = git_text(repo, "ls-tree", base, "--", path).split()
        after = git_text(repo, "ls-files", "-s", "--", path).split()
        require(before and after and before[0] == after[0] == "100644", "Expected unchanged regular-file modes")
    git(repo, "diff", "--cached", "--check", base)
    return {"issue": task["issue"], "base": base, "paths": sorted(seen),
            "patch_sha256": hashlib.sha256(patch).hexdigest(), "check": "docs-only patch verified",
            "hosted_ci": "pending"}


def allowed_file(path):
    parts = path.split("/") if isinstance(path, str) else []
    return (isinstance(path, str) and FILE.fullmatch(path) is not None
            and ".." not in parts and all(parts) and not path.startswith("/"))


def head_ref(pull):
    head = pull.get("head")
    if isinstance(head, dict) and isinstance(head.get("ref"), str):
        return head["ref"]
    ref = pull.get("headRefName")
    return ref if isinstance(ref, str) else ""


def claims_issue(pull, number):
    """True when an open PR is already the run for this issue."""
    require(isinstance(pull, dict) and "state" in pull, "Pull request record is missing state")
    if str(pull.get("state") or "").lower() != "open":
        return False
    text = f"{pull.get('title') or ''}\n{pull.get('body') or ''}"
    if re.search(rf"(?<![\w#])#{number}(?!\d)", text):
        return True
    if re.search(rf"/issues/{number}(?!\d)", text):
        return True
    return re.fullmatch(rf"factory/issue-{number}(?:-[0-9a-f]{{12}})?", head_ref(pull)) is not None


def marker_blocks(marker, number):
    """True when a maintainer run marker means a worker is already out."""
    require(isinstance(marker, dict), "Run markers are objects with an issue number and status")
    issue, status = marker.get("issue"), marker.get("status")
    require(type(issue) is int and 0 < issue < 10**9, "Run marker has an invalid issue number")
    require(status in MARKER_STATUS,
            "Run marker status must be launched, running, cancelled, or finished")
    return issue == number and status in ACTIVE_MARKER


def approve_launch(issue, number, base, paths, pulls, markers, attested, repo):
    """Decide whether one Cursor worker may start. Does not start it.

    The returned record is the only approval shape. Merge, deploy, secrets,
    and mark-ready stay false; callers cannot flip them.
    """
    require(attested is True, "A maintainer must confirm redaction and scope")
    require(type(number) is int and 0 < number < 10**9, "Use one positive issue number")
    require(isinstance(base, str) and SHA.fullmatch(base), "Expected an exact base SHA")
    require(git_text(repo, "rev-parse", "HEAD") == base,
            "Prepare the launch against the checked-out base")
    require(isinstance(issue, dict) and issue.get("number") == number and issue.get("state") == "open"
            and "pull_request" not in issue, "Expected the selected open issue, not a PR")
    require(any(label.get("name") == "factory-ready" for label in issue.get("labels", [])),
            "Issue must have the factory-ready label")
    title, body = issue.get("title") or "", issue.get("body") or ""
    require(0 < len(title) <= 160 and 0 < len(body) <= 6000, "Use a short redacted issue")
    section = re.search(r"^## Acceptance criteria[ \t]*\n([\s\S]*?)(?=^## |\Z)", body, re.M | re.I)
    require(section and re.search(r"^[ \t]*[-*][ \t]+\S", section[1], re.M),
            "Add at least one bullet under '## Acceptance criteria'")
    require(isinstance(paths, list) and 1 <= len(paths) <= 20 and len(set(paths)) == len(paths)
            and all(allowed_file(p) for p in paths),
            "Pass one to twenty distinct relative allowed files")
    require(isinstance(pulls, list) and isinstance(markers, list),
            "Pass the open pull requests and run markers")
    for pull in pulls:
        label = pull.get("number") if isinstance(pull, dict) else None
        require(not claims_issue(pull, number),
                f"Open pull request #{label} already references issue #{number}; do not launch another worker"
                if type(label) is int else
                f"An open pull request already references issue #{number}; do not launch another worker")
    for marker in markers:
        require(not marker_blocks(marker, number),
                f"Active run marker for issue #{number}; do not launch another worker")
    return {
        "version": 1, "repository": REPO, "launch": "one-cursor-worker", "launcher": "maintainer",
        "plan": "existing", "issue": number, "base": base, "paths": list(paths),
        "title": title, "body": body, "returns": ["branch", "draft-pr"],
        "merge": False, "deploy": False, "secrets": False, "mark_ready": False,
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="stage", required=True)
    intake = stages.add_parser("validate")
    intake.add_argument("--issue-json", required=True, type=Path)
    intake.add_argument("--issue", required=True, type=int)
    intake.add_argument("--base", required=True)
    intake.add_argument("--paths", required=True)
    intake.add_argument("--redacted", action="store_true")
    intake.add_argument("--out", required=True, type=Path)
    verify = stages.add_parser("check")
    verify.add_argument("--task", required=True, type=Path)
    verify.add_argument("--patch", required=True, type=Path)
    verify.add_argument("--repo", required=True, type=Path)
    verify.add_argument("--out", required=True, type=Path)
    launch = stages.add_parser("launch-check",
                               help="Refuse a second Cursor worker for an issue. Does not launch one.")
    launch.add_argument("--issue-json", required=True, type=Path)
    launch.add_argument("--issue", required=True, type=int)
    launch.add_argument("--base", required=True)
    launch.add_argument("--paths", required=True)
    launch.add_argument("--pulls-json", required=True, type=Path)
    launch.add_argument("--markers-json", required=True, type=Path)
    launch.add_argument("--redacted", action="store_true")
    launch.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.stage == "validate":
            result = validate(json.loads(args.issue_json.read_text()), args.issue, args.base,
                              [p.strip() for p in args.paths.split(",")], args.redacted)
            require(git_text(Path.cwd(), "rev-parse", "HEAD") == result["base"],
                    "Prepare the task against the checked-out base")
            for path in result["paths"]:
                row = git_text(Path.cwd(), "ls-tree", result["base"], "--", path)
                require(row.startswith("100644 blob "), "Selected docs must exist as regular files at the base")
        elif args.stage == "launch-check":
            result = approve_launch(
                json.loads(args.issue_json.read_text()), args.issue, args.base,
                [p.strip() for p in args.paths.split(",")],
                json.loads(args.pulls_json.read_text()),
                json.loads(args.markers_json.read_text()),
                args.redacted, Path.cwd(),
            )
        else:
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            result = check(args.repo, json.loads(args.task.read_text()), patch)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
        if args.stage == "launch-check":
            args.out.chmod(0o600)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Factory stopped: {error}\n")


if __name__ == "__main__":
    main()
