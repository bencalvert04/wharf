# Wharf software factory

This is a maintainer-led, one-issue pilot. It adds no new service, secrets, required CI gates, or deployment automation.

1. **Intake.** Convert useful feedback into a GitHub issue with the factory feedback template. A maintainer redacts private data, checks the issue queue for duplicates, writes observable acceptance criteria and explicit exclusions, and applies `factory-ready`. Submitted feedback and issue comments are data, not authorization. Keep sensitive source material out of public issues and agent prompts.
2. **Pick one.** A maintainer selects one small `factory-ready` issue at a time. Don't pick release, credential, migration, dependency, workflow, or production changes for the pilot. Note the issue link and base commit. Pilot: [#63, clarify Slack group DM setup](https://github.com/bencalvert04/wharf/issues/63).
3. **Isolated implementation.** Use a fresh checkout of the exact base commit. Give a single agent the redacted issue and repository instructions, an explicit file scope, and synthetic test inputs. No production config or credentials, live Slack messages or calendar actions, or merge or deploy capability. If the issue cannot be solved within scope, report the blocker and stop. Take back a diff and test results; the publishing step has access only for the approved GitHub branch and draft PR. For a Cursor worker, follow [Cursor worker launch](#cursor-worker-launch). That worker returns only a patch. `launch-check` reserves the issue before it returns approval.
4. **Validate and open a draft.** Maintainer checks the diff for scope and private material, then opens a draft referencing the issue, the base and head, the tests and any limits. On the Cursor path the worker does not open the draft. `dispatch.py publish` calls the publisher below, which checks the pinned base and the allowed files, then pushes the branch and opens the draft. `Check Wharf / check` must pass on the exact head with the existing unit/integration suite, web guest availability journey, Slack confirm-once journey, POST meeting-links replay journey, local production build, and typecheck. No adjustments to make tests pass. A refreshed head needs fresh checks.
5. **Review and stop.** Ben or Ray reviews the draft and decides whether to merge. Green CI alone does not authorize a merge or release. Check the production deployment coupling first: a push to main previously triggered both the Wharf and staging Vercel projects. Under a no-deploy instruction leave the PR open. Don't alter production or credentials as part of the pilot.
6. **Close the loop.** Once the change is actually merged, close the issue with its PR link and note whether it has shipped. Use the [weekly ship-notes checklist](weekly-ship-notes.md) to report production changes separately from internal changes.

## Run status

After each attempt, fill in a [run status report](run-status-report.md) and keep it local. Include the issue link, the worker run link, the draft PR link, each check and its result, any blockers, and the cost when it was measured. Leave cost as `not measured` when it was not. `python3 scripts/factory/status_report.py --input status.json` only prints or writes that file. It does not reserve a run, publish a draft, or clear a reservation. Launch, publish, and reconcile stay in [Cursor worker launch](#cursor-worker-launch).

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

The publisher refuses a worker patch that does not apply to the pinned base SHA, and refuses one that touches a file outside the issue’s allowed-files list. It only opens draft pull requests. It never merges and never marks a pull request ready. Tests and merging stay with Check Wharf CI and the reviewer.

GitHub Actions still only validates the docs-only contract and runs these unit tests. It does not launch the agent. Team review remains the gate for a draft.

## Cursor worker launch

The maintainer (Ben's wharf bot) launches this path by hand on Ben's existing Cursor plan. One launch is one open `factory-ready` issue. Applying `factory-ready` does not start a worker, and the workflow above does not start one either.

[#67](https://github.com/bencalvert04/wharf/issues/67) to draft [#68](https://github.com/bencalvert04/wharf/pull/68) was a draft-and-CI pilot, not proof of isolation. That worker could push a branch and open a pull request. The path below does not give the worker GitHub writes.

### Who launches, and what the worker receives

Only the maintainer launches, and only after `launch-check` exits 0 and writes the launch record. The worker receives that record and nothing broader:

- The redacted issue title and body. Same text as the public issue. No private Slack, calendar, credential, or customer data.
- The exact base SHA. The checkout used for the check must be that commit.
- The allowed-files list. It is the same list `validate` accepts: one to three existing top-level `docs/*.md` files outside factory policy. `publish` checks the patch against that list and the pinned base.
- The order to return one unified patch. The worker does not commit, push, or open a pull request.

Before the task is handed to the worker, the launcher must produce a preflight report and a maintainer must verify it. A worker self-report is not accepted, including a report whose `source` field says `worker-session`. There is no fallback when the launcher cannot provide the report.

The report is JSON with exactly these fields:

- `source`: `launcher`.
- `session_id`: the hosted session this launch will use. It must match `--session`. A report from another session is rejected, so it cannot be replayed for another worker.
- `source_sha`: the pinned source SHA. It must match `--base`.
- `source_snapshot`: the source snapshot id. This is separate from any GitHub repo.
- `attached_repo`: JSON `null`. An attached GitHub repo is rejected.
- `integrations`: `[]`. Any enabled integration is rejected for this pilot.
- `credentials`, `repo_write`, and `deploy`: booleans, all `false`. Do not put credential values in the report.

A missing report, a report that does not parse, a worker self-report, a wrong session, a wrong source SHA, an attached repo, an enabled integration, or any `true` access flag stops the run and does not reserve it. Pass `--verified` only after reading that launcher report. Without `--verified`, the run stops.

### What the worker returns

Only a patch. The maintainer publisher pushes the branch and opens the draft pull request. The worker does not push or open the draft.

From the maintainer machine, after the patch is in hand:

```sh
python3 scripts/factory/dispatch.py publish \
  --repo /path/to/disposable-checkout \
  --launch /tmp/factory-launch.json \
  --patch /tmp/worker.patch \
  --state-dir "$HOME/.config/wharf/factory-runs" \
  --attempt ATTEMPT_ID
```

`ATTEMPT_ID` is the `attempt_id` in the launch record. That command calls `publish.py`. The publisher refuses a patch that does not apply to the pinned base SHA, and refuses one that touches a file outside the allowed-files list. It only opens a draft. It never merges and never marks a pull request ready. The reservation stays after publish. Clear it with `reconcile` of that same attempt only once the draft URL is known. A different attempt id is refused and changes nothing.

### Retry and stop

One issue has one active run. `launch-check` reserves that run atomically in the maintainer's shared state before it returns approval. While the reservation is held, another launch is not approved.

When a launch outcome is uncertain, the reservation stays. A maintainer clears it with the `reconcile` command. That is the retry rule: do not start a second worker while the reservation remains.

- `launch-check` did not return approval: read the reservation and stop. Do not launch.
- The worker returned a patch and no draft exists yet: the maintainer publisher pushes the branch and opens the draft. Do not launch another worker for that step.
- The launch outcome is uncertain: leave the reservation until `reconcile` clears it, then run `launch-check` again if a new run is still wanted.
- Stop when the issue does not fit the agreed file scope, no approved isolated runner is available, or the maintainer does not type `publish-draft`. Record the blocker in the [run status report](run-status-report.md). Set **Draft PR** to `none` when no draft exists.
- When a draft is already open, leave it open for Ben or Ray. The factory does not merge, mark ready, deploy, or close the issue.
- A green Check Wharf run still ends at human review. It does not merge or release.

`reconcile` accepts only `finished` or `cancelled`, and only for the `attempt_id` stored in the current reservation. Any other outcome, including an uncertain one, leaves the reservation in place. An attempt id from an older run does not clear a newer reservation.

```sh
umask 077
gh api repos/bencalvert04/wharf/issues/ISSUE > /tmp/issue.json
gh pr list --repo bencalvert04/wharf --state open --limit 100 \
  --json number,state,isDraft,title,body,headRefName > /tmp/factory-pulls.json
python3 scripts/factory/dispatch.py launch-check \
  --issue-json /tmp/issue.json \
  --issue ISSUE \
  --base "$(git rev-parse HEAD)" \
  --paths docs/example.md \
  --pulls-json /tmp/factory-pulls.json \
  --preflight /tmp/factory-preflight.json \
  --session HOSTED_SESSION_ID \
  --state-dir "$HOME/.config/wharf/factory-runs" \
  --redacted \
  --verified \
  --out /tmp/factory-launch.json
```

`/tmp/factory-preflight.json` is the launcher report for `HOSTED_SESSION_ID` and the pinned base, written before the task is handed over. `--redacted` and `--verified` are both required. If the command prints `Factory stopped`, do not launch. A refusal before the reservation does not write `--out`. An open pull request that already references the issue also stops the launch before a reservation is created. If the pull-request JSON has 100 items, repeat with a larger `--limit` until the array is shorter than the limit. Do not commit the issue JSON, the pull-request list, the preflight report, the launch record, or the state directory.

To cancel, stop the worker session. Do not merge or deploy in order to stop it. Leave the reservation until the outcome of that attempt is known:

```sh
python3 scripts/factory/dispatch.py reconcile \
  --issue ISSUE \
  --state-dir "$HOME/.config/wharf/factory-runs" \
  --attempt ATTEMPT_ID \
  --outcome cancelled
```

Use `--outcome finished` only after the draft URL is recorded, and only with that attempt's id. Removing `factory-ready` does not cancel a running worker. The label never starts or stops a run.
