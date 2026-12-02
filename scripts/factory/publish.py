#!/usr/bin/env python3
"""Maintainer-only draft publisher. Never make this available to the worker."""
import argparse
import json
from pathlib import Path
import subprocess

from dispatch import MAX_PATCH, REPO, check, git, git_text, require, validate

REMOTE = f"https://github.com/{REPO}.git"


def gh(*args):
    p = subprocess.run(["gh", *args], check=True, text=True, capture_output=True)
    return p.stdout.strip()


def publish(repo, task, patch):
    number = task.get("issue")
    require(type(number) is int and 0 < number < 10**9, "Invalid issue number")
    # GitHub is the source of truth: check that the approved issue hasn't changed.
    issue = json.loads(gh("api", f"repos/{REPO}/issues/{number}"))
    current = validate(issue, number, task.get("base"), task.get("paths"), True)
    require(current == task, "The issue changed after dispatch; revalidate before publishing")
    base = gh("api", f"repos/{REPO}/git/ref/heads/main", "--jq", ".object.sha")
    require(base == task["base"], "Default branch advanced; dispatch again against its new base")
    branch = f"factory/issue-{number}-{base[:12]}"
    require(not git_text(repo, "ls-remote", "--heads", REMOTE, f"refs/heads/{branch}"),
            "This attempt already has a remote branch; inspect it rather than overwriting it")
    result = check(repo, task, patch)
    print(json.dumps(result, indent=2), flush=True)
    print(git_text(repo, "diff", "--cached", base), flush=True)
    require(input("Type publish-draft after reviewing the exact diff: ") == "publish-draft",
            "No draft was requested. Discard this disposable checkout.")
    require(gh("api", f"repos/{REPO}/git/ref/heads/main", "--jq", ".object.sha") == base,
            "Default branch advanced during review; re-dispatch")
    git(repo, "commit", "-m", f"docs: factory issue #{number}")
    head = git_text(repo, "rev-parse", "HEAD")
    # Never push to main or overwrite a concurrent attempt at this branch.
    git(repo, "push", f"--force-with-lease=refs/heads/{branch}:", REMOTE,
        f"{head}:refs/heads/{branch}")
    body = (
        f"Refs #{number}\n\n"
        f"Factory docs-only pilot. Base: `{base}`. Head: `{head}`.\n\n"
        f"Selected files: {', '.join(result['paths'])}.\n"
        f"Patch SHA-256: `{result['patch_sha256']}`.\n\n"
        "The maintainer reviewed the exact diff. Scope and whitespace checks passed. "
        "Check Wharf CI is pending; human review and merge are required.\n"
    )
    try:
        return gh("pr", "create", "--repo", REPO, "--base", "main", "--head", branch,
                  "--draft", "--title", f"Docs: factory issue #{number}", "--body", body)
    except subprocess.CalledProcessError as error:
        raise ValueError(f"Branch {branch} was pushed. Check for an existing draft before retrying PR creation.") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--patch", type=Path, required=True)
    args = parser.parse_args()
    try:
        with args.patch.open("rb") as stream:
            patch = stream.read(MAX_PATCH + 1)
        print(publish(args.repo, json.loads(args.task.read_text()), patch))
    except (ValueError, EOFError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Factory stopped: {error}\n")


if __name__ == "__main__":
    main()
