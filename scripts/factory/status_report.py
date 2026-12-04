#!/usr/bin/env python3
"""Fill a factory run status report locally. Never posts it."""
import argparse
import json
import re
import sys
from pathlib import Path

FORBIDDEN_FLAGS = {"--publish", "--share", "--send", "--post", "--merge", "--ready"}
MAX_INPUT = 65536
ISSUE_URL = re.compile(r"https://github\.com/bencalvert04/wharf/issues/[1-9][0-9]{0,8}\Z")
PR_URL = re.compile(r"https://github\.com/bencalvert04/wharf/pull/[1-9][0-9]{0,8}\Z")
RUN_URL = re.compile(
    r"https://cursor\.com/agents/[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z|"
    r"https://github\.com/bencalvert04/wharf/actions/runs/[1-9][0-9]{0,15}\Z"
)
COST = re.compile(r"(?:not measured|\$[0-9]{1,6}\.[0-9]{2} USD|[0-9]{1,9} tokens)\Z")
SECRET = re.compile(
    r"(ghp_|github_pat_|sk-|xox[baprs]-|AKIA|hooks\.slack|BEGIN [A-Z ]*PRIVATE KEY)",
    re.I,
)
RESULTS = {"pass", "fail", "pending", "skipped"}
REQUIRED = {"issue", "worker_run", "draft_pr", "checks", "blockers"}
OPTIONAL = {"cost"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plain(value, limit, label):
    require(isinstance(value, str), f"{label} must be text")
    require(value == value.strip() and 1 <= len(value) <= limit, f"{label} is blank, padded, or too long")
    require(all(32 <= ord(char) < 127 for char in value), f"{label} must be plain text")
    require(SECRET.search(value) is None, f"{label} looks like a credential")
    return value


def link_or_none(value, pattern, label):
    text = plain(value, 200, label)
    require(text == "none" or pattern.fullmatch(text), f"{label} must be none or an allowed https link")
    return text


def issue_link(value):
    text = plain(value, 200, "Issue")
    require(
        ISSUE_URL.fullmatch(text) is not None,
        "Issue must be an https://github.com/bencalvert04/wharf/issues/N link",
    )
    return text


def bullets(label, items, empty):
    if not items:
        return f"- **{label}:** {empty}"
    if len(items) == 1:
        return f"- **{label}:** {items[0]}"
    lines = "\n".join(f"  - {item}" for item in items)
    return f"- **{label}:**\n{lines}"


def render_report(data):
    require(isinstance(data, dict), "Status input must be an object")
    require(REQUIRED <= set(data) <= REQUIRED | OPTIONAL, "Unexpected status field")
    issue = issue_link(data["issue"])
    worker = link_or_none(data["worker_run"], RUN_URL, "Worker run")
    draft = link_or_none(data["draft_pr"], PR_URL, "Draft PR")
    require(isinstance(data["checks"], list) and len(data["checks"]) <= 20, "Checks must be a list of at most 20")
    rendered_checks = []
    for index, item in enumerate(data["checks"], start=1):
        require(isinstance(item, dict), f"Check {index} must be an object")
        require({"name", "result"} <= set(item) <= {"name", "result", "detail"}, f"Check {index} has unexpected fields")
        name = plain(item["name"], 80, f"Check {index} name")
        require("`" not in name, f"Check {index} name cannot contain backticks")
        require(item["result"] in RESULTS, f"Check {index} result must be pass, fail, pending, or skipped")
        line = f"`{name}`: {item['result']}"
        if "detail" in item:
            line += f" - {plain(item['detail'], 200, f'Check {index} detail')}"
        rendered_checks.append(line)
    require(isinstance(data["blockers"], list) and len(data["blockers"]) <= 20, "Blockers must be a list of at most 20")
    blockers = [plain(item, 200, f"Blocker {index}") for index, item in enumerate(data["blockers"], start=1)]
    cost = "not measured" if "cost" not in data else plain(data["cost"], 40, "Cost")
    require(COST.fullmatch(cost), "Cost must be 'not measured', '$1.20 USD', or '1200 tokens'")
    parts = [
        "# Factory run status",
        "",
        "Local report. This command did not post it.",
        "",
        f"- **Issue:** {issue}",
        f"- **Worker run:** {worker}",
        f"- **Draft PR:** {draft}",
        bullets("Checks", rendered_checks, "Not run"),
        bullets("Blockers", blockers, "None"),
        f"- **Cost:** {cost}",
    ]
    return "\n".join(parts) + "\n"


def refuse_external(argv):
    for arg in argv:
        if arg.split("=", 1)[0] in FORBIDDEN_FLAGS:
            return True
    return False


def main():
    if refuse_external(sys.argv[1:]):
        sys.stderr.write("Refusing to post. The run status report stays local until a person shares it.\n")
        raise SystemExit(2)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        blob = args.input.read_bytes()
        require(len(blob) <= MAX_INPUT, "Input is too large")
        report = render_report(json.loads(blob.decode()))
        if args.out is not None:
            args.out.write_text(report)
        sys.stdout.write(report)
    except (ValueError, OSError, UnicodeError, json.JSONDecodeError) as error:
        parser.exit(1, f"Status report stopped: {error}\n")


if __name__ == "__main__":
    main()
