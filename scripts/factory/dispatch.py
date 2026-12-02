#!/usr/bin/env python3
"""Trusted foreman for Wharf's docs-only factory pilot."""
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
        else:
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            result = check(args.repo, json.loads(args.task.read_text()), patch)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    except (ValueError, OSError) as error:
        parser.exit(1, f"Factory stopped: {error}\n")


if __name__ == "__main__":
    main()
