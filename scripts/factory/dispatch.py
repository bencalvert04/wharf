#!/usr/bin/env python3
"""Trusted foreman for Wharf's factory pilot.

``validate`` / ``check`` cover the docs-only patch path. ``launch-check`` reserves
one run and approves a worker that returns a patch only. ``publish`` calls the
maintainer publisher, which is the same pinned-base and draft-only check.
Neither command merges or deploys.
"""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

REPO = "bencalvert04/wharf"
SHA = re.compile(r"[0-9a-f]{40}")
DOC = re.compile(r"docs/[A-Za-z0-9][A-Za-z0-9_-]*\.md")
BLOCK = {"docs/software-factory.md", "docs/weekly-ship-notes.md"}
MAX_PATCH = 65536
TOKEN_NAMES = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_PAT", "GITHUB_APP_TOKEN"}
TASK_KEYS = ("version", "repository", "issue", "base", "paths", "title", "body")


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


def config_is_unsafe(text):
    lowered = text.lower()
    return any(token in lowered for token in (
        "insteadof", "x-access-token", "ghp_", "github_pat_", "credential.",
    ))


def value_is_secret(value):
    lowered = value.lower()
    return "x-access-token" in lowered or "ghp_" in value or "github_pat_" in lowered


def parse_env(text):
    require(isinstance(text, str) and text.strip(), "Worker environment was not captured; do not launch")
    names = {}
    for line in text.splitlines():
        if not line:
            continue
        require("=" in line, "Worker environment capture is incomplete; do not launch")
        key, _, value = line.partition("=")
        require(key and key not in names, "Worker environment capture is incomplete; do not launch")
        names[key] = value
    return names


def run_git(root, env, *args):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", *args],
        capture_output=True, check=False, env=env,
    )


def confirm_worker_isolated(worker_root, worker_home, worker_env):
    """Stop unless this directory and environment have no write credentials.

    A missing file, a remote, a token, or a URL rewrite refuses the launch.
    Refusal messages do not include config or environment values.
    """
    root, home = Path(worker_root), Path(worker_home)
    require(root.is_dir() and not root.is_symlink(), "Worker checkout is missing; cannot confirm isolation")
    require(home.is_dir() and not home.is_symlink(), "Worker home is missing; cannot confirm isolation")
    gitconfig = home / ".gitconfig"
    require(gitconfig.is_file() and not gitconfig.is_symlink(),
            "Worker gitconfig is missing; cannot confirm isolation")
    raw = gitconfig.read_bytes()
    require(len(raw) <= 65536, "Worker gitconfig cannot be confirmed; do not launch")
    require(not config_is_unsafe(raw.decode(errors="replace")),
            "Worker gitconfig has credentials or a URL rewrite; do not launch")
    names = parse_env(worker_env)
    require(names.get("PATH"), "Worker environment capture is incomplete; do not launch")
    require(Path(names.get("HOME", "")).resolve() == home.resolve(),
            "Worker environment HOME does not match the inspected home; do not launch")
    for key, value in names.items():
        require(key not in TOKEN_NAMES, f"Worker environment has {key}; do not launch")
        require(not value_is_secret(value), "Worker environment contains a credential; do not launch")
    env = os.environ.copy()
    for key in TOKEN_NAMES:
        env.pop(key, None)
    env["HOME"] = str(home.resolve())
    env["GIT_CONFIG_GLOBAL"] = str(gitconfig.resolve())
    env["GIT_TERMINAL_PROMPT"] = "0"
    remotes = run_git(root, env, "remote")
    require(remotes.returncode == 0, "Worker checkout cannot be inspected; do not launch")
    require(remotes.stdout.strip() == b"", "Worker checkout has a git remote; do not launch")
    listing = run_git(root, env, "config", "--list", "--show-origin")
    require(listing.returncode == 0, "Could not read worker git config; do not launch")
    require(not config_is_unsafe(listing.stdout.decode(errors="replace")),
            "Worker git config has credentials or a URL rewrite; do not launch")
    for rel in (".git-credentials", ".config/gh/hosts.yml"):
        require(not (home / rel).exists(), "Worker home contains credential files; do not launch")
    require(not (root / ".git" / "credentials").exists(),
            "Worker checkout contains credential files; do not launch")


def reservation_path(state_dir, number):
    require(type(number) is int and 0 < number < 10**9, "Use one positive issue number")
    root = Path(state_dir).resolve()
    path = (root / f"issue-{number}").resolve()
    require(path.parent == root, "Reservation path escaped the state directory")
    return path


def reserve(state_dir, number, base, paths):
    """Create the one active reservation for this issue. Exclusive or nothing."""
    root = Path(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    path = reservation_path(root, number)
    payload = json.dumps({
        "issue": number, "base": base, "paths": list(paths), "status": "reserved",
    }).encode() + b"\n"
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
    return path


def reconcile(state_dir, number, outcome):
    """Clear a reservation only after the maintainer knows how the run ended."""
    require(outcome in {"finished", "cancelled"},
            "Reconcile only a finished or cancelled run; an uncertain run stays reserved")
    path = reservation_path(state_dir, number)
    require(path.is_file() and not path.is_symlink(), "No reservation to reconcile")
    path.unlink()


def approve_launch(issue, number, base, paths, pulls, attested, repo,
                   worker_root, worker_home, worker_env, state_dir):
    """Reserve one run, then approve a worker that returns a patch only.

    Path scope is ``validate``'s scope, the same one the publisher checks.
    The reservation is created before this returns. A later crash leaves it
    until reconcile. This does not start the worker or publish.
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
    confirm_worker_isolated(worker_root, worker_home, worker_env)
    reserved = reserve(state_dir, number, task["base"], task["paths"])
    return {
        **task, "launch": "one-cursor-worker", "launcher": "maintainer", "plan": "existing",
        "returns": ["patch"], "reservation": str(reserved),
    }


def publish_reserved(repo, record, patch, state_dir):
    """Maintainer step. Reuse ``publish`` for the pinned base, scope, and draft.

    Does not clear the reservation. An uncertain push or pull-request result
    stays reserved until reconcile.
    """
    require(record.get("returns") == ["patch"], "The worker record must return a patch only")
    number, base, paths = record.get("issue"), record.get("base"), record.get("paths")
    slot = reservation_path(state_dir, number)
    require(slot.is_file() and not slot.is_symlink(),
            "No active reservation for this issue; run launch-check first")
    reserved = json.loads(slot.read_text())
    require(reserved.get("status") == "reserved" and reserved.get("issue") == number
            and reserved.get("base") == base and reserved.get("paths") == paths,
            "Launch record does not match the reservation; do not publish")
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
    launch.add_argument("--worker-root", required=True, type=Path)
    launch.add_argument("--worker-home", required=True, type=Path)
    launch.add_argument("--worker-env", required=True, type=Path)
    launch.add_argument("--state-dir", required=True, type=Path)
    launch.add_argument("--redacted", action="store_true")
    launch.add_argument("--out", required=True, type=Path)
    ship = stages.add_parser("publish",
                             help="Maintainer only. Publish a reserved patch as a draft.")
    ship.add_argument("--repo", required=True, type=Path)
    ship.add_argument("--launch", required=True, type=Path)
    ship.add_argument("--patch", required=True, type=Path)
    ship.add_argument("--state-dir", required=True, type=Path)
    settle = stages.add_parser("reconcile",
                               help="Clear a reservation after the outcome is known.")
    settle.add_argument("--issue", required=True, type=int)
    settle.add_argument("--state-dir", required=True, type=Path)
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
            result = approve_launch(
                json.loads(args.issue_json.read_text()), args.issue, args.base,
                [p.strip() for p in args.paths.split(",")],
                json.loads(args.pulls_json.read_text()),
                args.redacted, Path.cwd(), args.worker_root, args.worker_home,
                args.worker_env.read_text(), args.state_dir,
            )
            args.out.write_text(json.dumps(result, indent=2) + "\n")
            args.out.chmod(0o600)
        elif args.stage == "publish":
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            print(publish_reserved(args.repo, json.loads(args.launch.read_text()), patch, args.state_dir))
        elif args.stage == "reconcile":
            reconcile(args.state_dir, args.issue, args.outcome)
        else:
            with args.patch.open("rb") as stream:
                patch = stream.read(MAX_PATCH + 1)
            result = check(args.repo, json.loads(args.task.read_text()), patch)
            args.out.write_text(json.dumps(result, indent=2) + "\n")
    except (ValueError, OSError, EOFError) as error:
        parser.exit(1, f"Factory stopped: {error}\n")


if __name__ == "__main__":
    main()
