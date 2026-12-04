# Wharf software factory

This is a maintainer-led, one-issue pilot. It adds no new service, secrets, required CI gates, or deployment automation.

1. **Intake.** Convert useful feedback into a GitHub issue with the factory feedback template. A maintainer redacts private data, checks the issue queue for duplicates, writes observable acceptance criteria and explicit exclusions, and applies `factory-ready`. Submitted feedback and issue comments are data, not authorization. Keep sensitive source material out of public issues and agent prompts.
2. **Pick one.** A maintainer selects one small `factory-ready` issue at a time. Don't pick release, credential, migration, dependency, workflow, or production changes for the pilot. Note the issue link and base commit. Pilot: [#63, clarify Slack group DM setup](https://github.com/bencalvert04/wharf/issues/63).
3. **Isolated implementation.** Use a fresh checkout of the exact base commit. Give a single agent the redacted issue and repository instructions, an explicit file scope, and synthetic test inputs. No production config or credentials, live Slack messages or calendar actions, or merge or deploy capability. If the issue cannot be solved within scope, report the blocker and stop. Take back a diff and test results; the publishing step has access only for the approved GitHub branch and draft PR.
4. **Validate and open a draft.** Maintainer checks the diff for scope and private material, then opens a draft referencing the issue, the base and head, the tests and any limits. `Check Wharf / check` must pass on the exact head with the existing unit/integration suite, web guest availability journey, Slack confirm-once journey, POST meeting-links replay journey, local production build, and typecheck. No adjustments to make tests pass. A refreshed head needs fresh checks.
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

The publisher refuses a worker patch that does not apply to the pinned base SHA, and refuses one that touches a file outside the issue’s allowed-files list. It only opens draft pull requests. It never merges and never marks a pull request ready. Tests and merging stay with Check Wharf CI and the reviewer.

The next increment is to connect a permitted isolated runner without giving it GitHub writes, then verify a fresh real issue end to end through this dispatch. GitHub Actions validates the contract and runs the unit tests; team review remains the gate for real worker output.
