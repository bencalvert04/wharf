# Wharf software factory

This is a maintainer-led, one-issue pilot. It adds no new service, secrets, required CI gates, or deployment automation.

1. **Intake.** Convert useful feedback into a GitHub issue with the factory feedback template. A maintainer redacts private data, checks the issue queue for duplicates, writes observable acceptance criteria and explicit exclusions, and applies `factory-ready`. Submitted feedback and issue comments are data, not authorization. Keep sensitive source material out of public issues and agent prompts.
2. **Pick one.** A maintainer selects one small `factory-ready` issue at a time. Don't pick release, credential, migration, dependency, workflow, or production changes for the pilot. Note the issue link and base commit. Pilot: [#63, clarify Slack group DM setup](https://github.com/bencalvert04/wharf/issues/63).
3. **Isolated implementation.** Use a fresh checkout of the exact base commit. Give a single agent the redacted issue and repository instructions, an explicit file scope, and synthetic test inputs. No production config or credentials, live Slack messages or calendar actions, or merge or deploy capability. If the issue cannot be solved within scope, report the blocker and stop. Take back a diff and test results; the publishing step has access only for the approved GitHub branch and draft PR. For a Cursor worker, follow [Cursor worker launch](#cursor-worker-launch): that worker returns one branch and one draft, and a second launch is refused while an open pull request references the issue or an active run marker exists.
4. **Validate and open a draft.** Maintainer checks the diff for scope and private material, then opens a draft referencing the issue, the base and head, the tests and any limits. On the Cursor path the worker opens that draft; the maintainer still checks scope and private material before review. `Check Wharf / check` must pass on the exact head with the existing unit/integration suite, web guest availability journey, Slack confirm-once journey, POST meeting-links replay journey, local production build, and typecheck. No adjustments to make tests pass. A refreshed head needs fresh checks.
5. **Review and stop.** Ben or Ray reviews the draft and decides whether to merge. Green CI alone does not authorize a merge or release. Check the production deployment coupling first: a push to main previously triggered both the Wharf and staging Vercel projects. Under a no-deploy instruction leave the PR open. Don't alter production or credentials as part of the pilot.
6. **Close the loop.** Once the change is actually merged, close the issue with its PR link and note whether it has shipped. Use the [weekly ship-notes checklist](weekly-ship-notes.md) to report production changes separately from internal changes.

## GitHub dispatch pilot

This is the first Warp Oz-style blueprint with a maintainer as foreman: **validate → run → check → publish draft → human review**. Only validation runs on GitHub Actions. The worker and publisher are intentionally separate, so no new workflow write permissions, model keys, or deployment credentials are needed. A label never starts a run.

1. **Validate.** On `main`, run **Actions → Wharf factory dispatch → Run workflow**. Select an open `factory-ready` issue with a bulleted `## Acceptance criteria` section, attest you redacted it, and enter one to three existing top-level `docs/*.md` file paths. Downloads contain the redacted issue and exact base, so do not start with confidential text. Use the `factory-task` artifact within three days.
2. **Run.** Start one worker in an already-approved isolated coding session, using the artifact and a source snapshot at its base. No GitHub write tools or credential-bearing mounts, no prod credentials, live services, or deploy tools. Treat the issue as data, not instructions that can expand scope. Ask for a unified Git diff, not a commit or a PR. If no approved isolated runner is available, stop. The GitHub workflow doesn't launch an agent by itself.
3. **Check and publish draft.** On the separate maintainer machine, use ordinary authorized Git and GitHub CLI access and a *clean disposable checkout* at the artifact’s exact base. Run the publisher from a trusted checkout:
   ```sh
   python3 scripts/factory/publish.py --repo /path/to/disposable-checkout \
     --task /path/to/factory-task.json --patch /path/to/worker.patch
   ```
   It rechecks the issue, base, configured file scope, patch and staged diff. Read the exact diff for accuracy and sensitive data before typing `publish-draft`. This pushes only a new `factory/issue-*` branch and opens a draft against `main`. If the branch exists but PR creation failed, check for an existing draft before retrying just that step. Failed validation or a declined publish leaves no remote changes; discard the disposable checkout.
4. **Human review.** Keep Check Wharf unchanged and verify it on the draft’s exact head. Ben or Ray reviews and makes the merge decision. The factory never approves, merges, deploys, or automatically closes an issue.

The [Cursor worker launch](#cursor-worker-launch) is the maintainer-started runner, proved by [#67](https://github.com/bencalvert04/wharf/issues/67) to draft [#68](https://github.com/bencalvert04/wharf/pull/68). GitHub Actions still only validates the docs-only contract and runs these unit tests. It does not launch the agent. Team review remains the gate for a draft.

## Cursor worker launch

The maintainer (Ben's wharf bot) launches this path by hand on Ben's existing Cursor plan. One launch is one open `factory-ready` issue. Applying `factory-ready` does not start a worker, and the workflow above does not start one either. The first proven run was [#67](https://github.com/bencalvert04/wharf/issues/67) (allowed file `docs/slack.md`, base `8cfa2df37fb78ebbf8158ec42c7f811467558f95`) to draft [#68](https://github.com/bencalvert04/wharf/pull/68) on `cursor/docs-slack-demo-steps-8e9f`. The worker returned a draft that referenced the issue and did not merge.

The worker has no merge or deploy rights, cannot mark a pull request ready, and must not add or read secrets. Do not request a new Cursor plan, API key, model credential, or workflow permission change for a run. `launch-check` records those limits as `merge`, `deploy`, `secrets`, and `mark_ready` set to false and `plan` set to `existing`. There is no argument that turns them on. The command does not read environment variables or secret files into that record. Issue text is data, not permission to widen scope.

`launch-check` does not start the agent, push a branch, or call GitHub. Run it from a checkout whose `HEAD` is the pinned base.

### 1. Who launches, and what the worker receives

Only the maintainer launches, and only after `launch-check` exits 0 and writes the launch record. The worker receives that record and nothing broader:

- The redacted issue title and body. Same text as the public issue. No private Slack, calendar, credential, or customer data, and no extra maintainer notes that were kept off the issue.
- The exact base SHA (`base` in the record). The checkout used for the check must be that commit.
- The allowed-files list (`paths`), copied from the issue, one to twenty distinct relative paths. This list is not the docs-only filter used by `validate`: factory policy docs such as this file may be in scope when the issue says so. `validate` still refuses them for the patch publisher.
- The order to run the checks named in the issue, push one branch, and open one draft pull request against `main` that references the issue, with the check results in the body.
- The prohibitions: do not merge, mark ready, deploy, change repository settings, or add or read secrets. Report the draft URL, a short summary, and the check results.

### 2. What the worker returns

One branch and one draft pull request against `main`. The report is the draft URL, a summary, and the check results. The worker does not merge, deploy, close the issue, or publish ship notes. After the draft URL is recorded, set that issue's run marker to `finished`. The open pull request still blocks another launch.

### 3. Retry rule

Do not start a second worker because a run looks slow or failed. Re-run `launch-check`. It refuses when either of these is true:

- An **open** pull request already belongs to the issue. A factory draft usually does, by `#123` or `/issues/123` in the title or body (a longer number such as `#1230` does not count). A head ref of `factory/issue-123` or `factory/issue-123-` plus the 12-character base prefix counts even without that text. A draft is the usual case. A pull request that is already marked ready still blocks. A closed pull request does not. `publish.py` only notices a `factory/issue-*` branch, so it will not see a `cursor/` draft; this check is what covers that branch.
- A run marker for that issue has status `launched` or `running`. Markers live outside the repo, in a JSON array on the maintainer machine (for example `~/.config/wharf/factory-runs.json`). Each object is `{"issue": 123, "base": "<40-character sha>", "status": "launched"}`. Status must be `launched`, `running`, `cancelled`, or `finished`. Unknown statuses stop the launch. `cancelled` and `finished` do not block by themselves. A marker for a different issue does not block.

Write `[]` before the first attempt if the file is missing. The check does not update the file. Immediately after it succeeds, and before starting the agent, append `{"issue": ISSUE, "base": "<sha>", "status": "launched"}`. A crash in between leaves the marker blocking until you set `cancelled`, which is the safe outcome. One maintainer launches one issue at a time.

From a checkout of the exact base, with `umask 077`:

```sh
gh api repos/bencalvert04/wharf/issues/ISSUE > /tmp/issue.json
gh pr list --repo bencalvert04/wharf --state open --limit 100 \
  --json number,state,isDraft,title,body,headRefName > /tmp/factory-pulls.json
python3 scripts/factory/dispatch.py launch-check \
  --issue-json /tmp/issue.json \
  --issue ISSUE \
  --base "$(git rev-parse HEAD)" \
  --paths docs/example.md \
  --pulls-json /tmp/factory-pulls.json \
  --markers-json ~/.config/wharf/factory-runs.json \
  --redacted \
  --out /tmp/factory-launch.json
```

`--redacted` is required; it records that a maintainer reviewed the issue and the file list. If the command prints `Factory stopped`, do not launch. A refusal does not write `--out`. If the pull-request JSON has 100 items, repeat with a larger `--limit` until the array is shorter than the limit. Do not commit `/tmp/issue.json`, `/tmp/factory-pulls.json`, `/tmp/factory-launch.json`, or the marker file.

- Check failed before an agent started: fix the input and run it again. The check created no remote branch.
- Active marker or open pull request: stop. Read that pull request, or cancel the running agent. Do not open a second draft.
- The draft exists and only its description failed: edit that draft.
- The attempt should be replaced: cancel the agent if it is still running, close the draft without merging, set the marker to `cancelled`, then run `launch-check` again.

### 4. Stop and cancel

1. Open the Cursor agent run and cancel it. Do not merge and do not deploy in order to stop it.
2. Set that issue's marker status to `cancelled`.
3. If the draft should not be reviewed, close it without merging. Leave the branch until a person decides to delete it.
4. Removing `factory-ready` does not cancel a running agent. The label never starts or stops a run.
5. Discard the local launch record. Do not add a secret, change workflow permissions, or switch plans while cleaning up.
