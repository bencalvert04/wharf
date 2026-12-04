#!/usr/bin/env python3
"""Trusted foreman for Wharf's factory pilot.

``validate`` / ``check`` cover the docs-only patch path. ``launch-check`` reserves
one run and approves a worker that returns a patch only. ``publish`` calls the
maintainer publisher, which is the same pinned-base and draft-only check.
Neither command merges or deploys.
"""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path

REPO = "bencalvert04/wharf"
SHA = re.compile(r"[0-9a-f]{40}")
DOC = re.compile(r"docs/[A-Za-z0-9][A-Za-z0-9_-]*\.md")
BLOCK = {"docs/software-factory.md", "docs/weekly-ship-notes.md"}
MAX_PATCH = 65536
TASK_KEYS = ("version", "repository", "issue", "base", "paths", "title", "body")
PREFLIGHT_KEYS = (
    "source", "session_id", "source_sha", "source_snapshot", "attached_repo",
    "integrations", "credentials", "repo_write", "deploy",
)
ACCESS_FLAGS = ("credentials", "repo_write", "deploy")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,200}")
ATTEMPT_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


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


def require_attempt_id(attempt_id):
    require(isinstance(attempt_id, str) and ATTEMPT_ID.fullmatch(attempt_id) is not None,
            "Expected the reservation attempt id")


def require_preflight(report, base, session_id, verified):
    """Stop unless a maintainer verified a launcher report for this session and pin.

    A worker self-report is never enough. The source snapshot and any attached
    GitHub repo are separate fields, and the attached repo must be absent.
    Integrations must be empty. There is no fallback when the launcher cannot
    supply this evidence.
    """
    require(verified is True, "A maintainer must verify the launcher preflight; do not launch")
    require(report is not None, "Launcher preflight is missing; do not launch")
    require(isinstance(report, dict) and set(report) == set(PREFLIGHT_KEYS),
            "Launcher preflight is unparseable; do not launch")
    require(report.get("source") == "launcher",
            "Worker self-reports are not accepted; do not launch")
    require(isinstance(session_id, str) and SESSION_ID.fullmatch(session_id) is not None,
            "Launcher did not provide the hosted session id; do not launch")
    require(report.get("session_id") == session_id,
            "Preflight session does not match the current session; do not launch")
    require(isinstance(report.get("source_sha"), str) and SHA.fullmatch(report["source_sha"]) is not None
            and report["source_sha"] == base,
            "Preflight source SHA does not match the pinned base; do not launch")
    require(isinstance(report.get("source_snapshot"), str)
            and SESSION_ID.fullmatch(report["source_snapshot"]) is not None,
            "Launcher preflight is missing the source snapshot; do not launch")
    require(report.get("attached_repo") is None,
            "Preflight has an attached GitHub repo; do not launch")
    integrations = report.get("integrations")
    require(isinstance(integrations, list), "Launcher preflight is unparseable; do not launch")
    require(integrations == [], "Preflight has an enabled integration; do not launch")
    for key in ACCESS_FLAGS:
        require(type(report.get(key)) is bool, "Launcher preflight is unparseable; do not launch")
        require(report[key] is False, f"Preflight shows {key.replace('_', ' ')}; do not launch")


@contextmanager
def state_lock(state_dir):
    root = Path(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    fd = os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def read_reservation(path):
    if not path.exists() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def reservation_path(state_dir, number):
    require(type(number) is int and 0 < number < 10**9, "Use one positive issue number")
    root = Path(state_dir).resolve()
    path = (root / f"issue-{number}").resolve()
    require(path.parent == root, "Reservation path escaped the state directory")
    return path


def reserve(state_dir, number, base, paths, session_id):
    """Create the one active reservation for this issue. Exclusive or nothing."""
    attempt_id = str(uuid.uuid4())
    payload = json.dumps({
        "issue": number, "base": base, "paths": list(paths), "session_id": session_id,
        "attempt_id": attempt_id, "status": "reserved",
    }).encode() + b"\n"
    with state_lock(state_dir):
        path = reservation_path(state_dir, number)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as error:
            raise ValueError(
                f"Active run reservation for issue #{number}; do not launch another worker"
            ) from error
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
    return path, attempt_id


def reconcile(state_dir, number, outcome, attempt_id):
    """Clear one attempt after its outcome is known. A mismatch changes nothing."""
    require(outcome in {"finished", "cancelled"},
            "Reconcile only a finished or cancelled run; an uncertain run stays reserved")
    require_attempt_id(attempt_id)
    path = reservation_path(state_dir, number)
    with state_lock(state_dir):
        current = read_reservation(path)
        require(current is not None and current.get("attempt_id") == attempt_id,
                "Reservation attempt does not match; nothing was changed")
        path.unlink()


def approve_launch(issue, number, base, paths, pulls, attested, repo, preflight, state_dir,
                   session_id, verified):
    """Reserve one run, then approve a worker that returns a patch only.

    Path scope is ``validate``'s scope, the same one the publisher checks.
    The reservation is created before this returns. A later crash leaves it
    until reconcile of this attempt. This does not start the worker or publish.
    """
    task = validate(issue, number, base, paths, attested)
    require(git_text(repo, "rev-parse", "HEAD") == base,
            "Prepare the launch against the checked-out base")
    for path in task["paths"]:
        row = git_text(repo, "ls-tree", base, "--", path)
        require(row.startswith("100644 blob "), "Allowed files must exist as regular files at the base")
    require(isinstance(pulls, list), "Pass the open pull requests")
    for pull in pulls:
        label = pull.get("number") if isinstance(pull, dict) else None
        require(not claims_issue(pull, number),
                f"Open pull request #{label} already references issue #{number}; do not launch another worker"
                if type(label) is int and not isinstance(label, bool) else
                f"An open pull request already references issue #{number}; do not launch another worker")
    require_preflight(preflight, task["base"], session_id, verified)
    reserved, attempt_id = reserve(state_dir, number, task["base"], task["paths"], session_id)
    return {
        **task, "launch": "one-cursor-worker", "launcher": "maintainer", "plan": "existing",
        "returns": ["patch"], "attempt_id": attempt_id, "session_id": session_id,
        "reservation": str(reserved),
        "preflight": {
            "source": "launcher", "session_id": session_id, "source_sha": task["base"],
            "attached_repo": None, "integrations": [], "credentials": False,
            "repo_write": False, "deploy": False,
        },
    }


def publish_reserved(repo, record, patch, state_dir, attempt_id):
    """Maintainer step. Reuse ``publish`` for the pinned base, scope, and draft.

    The attempt must be the current reservation. A mismatch does not publish
    and does not change the reservation. A successful publish also leaves it
    until reconcile of this same attempt.
    """
    require(record.get("returns") == ["patch"], "The worker record must return a patch only")
    require_attempt_id(attempt_id)
    require(record.get("attempt_id") == attempt_id, "Launch record attempt does not match; nothing was changed")
    number, base, paths = record.get("issue"), record.get("base"), record.get("paths")
    path = reservation_path(state_dir, number)
    with state_lock(state_dir):
        current = read_reservation(path)
        require(current is not None and current.get("status") == "reserved"
                and current.get("attempt_id") == attempt_id and current.get("issue") == number
                and current.get("base") == base and current.get("paths") == paths,
                "Reservation attempt does not match; nothing was changed")
    task = {key: record[key] for key in TASK_KEYS}
    from publish import publish
    return publish(repo, task, patch)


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
                               help="Reserve one run if the worker has no write credentials. Does not launch it.")
    launch.add_argument("--issue-json", required=True, type=Path)
    launch.add_argument("--issue", required=True, type=int)
    launch.add_argument("--base", required=True)
    launch.add_argument("--paths", required=True)
    launch.add_argument("--pulls-json", required=True, type=Path)
    launch.add_argument("--preflight", required=True, type=Path)
    launch.add_argument("--session", required=True)
    launch.add_argument("--state-dir", required=True, type=Path)
    launch.add_argument("--redacted", action="store_true")
    launch.add_argument("--verified", action="store_true")
    launch.add_argument("--out", required=True, type=Path)
    ship = stages.add_parser("publish",
                             help="Maintainer only. Publish a reserved patch as a draft.")
    ship.add_argument("--repo", required=True, type=Path)
    ship.add_argument("--launch", required=True, type=Path)
    ship.add_argument("--patch", required=True, type=Path)
    ship.add_argument("--state-dir", required=True, type=Path)
    ship.add_argument("--attempt", required=True)
    settle = stages.add_parser("reconcile",
                               help="Clear one attempt after its outcome is known.")
    settle.add_argument("--issue", required=True, type=int)
    settle.add_argument("--state-dir", required=True, type=Path)
    settle.add_argument("--attempt", required=True)
    settle.add_argument("--outcome", required=True, choices=("finished", "cancelled"))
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
            args.out.write_text(json.dumps(result, indent=2) + "\n")
        elif args.stage == "launch-check":
            require(args.preflight.is_file(), "Launcher preflight is missing; do not launch")
            try:
                preflight = json.loads(args.preflight.read_text())
            except json.JSONDecodeError as error:
                raise ValueError("Launcher preflight is unparseable; do not launch") from error
            result = approve_launch(
                json.loads(args.issue_json.read_text()), args.issue, args.base,
                [p.strip() for p in args.paths.split(",")],
                json.loads(args.pulls_json.read_text()),
                args.redacted, Path.cwd(), preflight, args.state_dir, args.session, args.verified,
            )
            args.out.write_text(json.dumps(result, indent=2) + "\n")
            args.out.chmod(0o600)
        elif args.stage == "publish":
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            print(publish_reserved(
                args.repo, json.loads(args.launch.read_text()), patch, args.state_dir, args.attempt,
            ))
        elif args.stage == "reconcile":
            reconcile(args.state_dir, args.issue, args.outcome, args.attempt)
        else:
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            result = check(args.repo, json.loads(args.task.read_text()), patch)
            args.out.write_text(json.dumps(result, indent=2) + "\n")
    except (ValueError, OSError, EOFError) as error:
        parser.exit(1, f"Factory stopped: {error}\n")


if __name__ == "__main__":
    main()
