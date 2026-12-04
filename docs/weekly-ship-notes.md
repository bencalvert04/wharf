# Weekly Wharf ship notes

Make a private draft each week, covering the period since the last approved note. No automatic publishing.

1. Collect successful deployments for the `wharf` production project, the exact commit SHA, the UTC completion time, and the production alias or live feature evidence. Never substitute a staging job, PR preview, green CI, or a merge. Verify that the PR commit is included in the production SHA and that the relevant route or feature is live. If rollout or flags cannot be verified, keep the change out of **Shipped**.
2. Separate customer-facing changes from internal CI or tooling. Put unverified work under **Not shipped** only if the reviewer needs it. Passing fixtures do not prove a live Slack installation or booking.
3. Give Ben or Ray the private draft and evidence links. Record approval of the exact text and intended destination. Do not publish without approval. If nothing customer-facing shipped, say so.

## Dry run

Build the private draft on this machine before anyone shares it. The command reads a local JSON file and prints Markdown. It does not post to Slack, email, GitHub, or anywhere else. Sharing waits until Ben or Ray approve the exact text and destination.

```sh
python3 scripts/factory/ship_notes.py --input scripts/factory/fixtures/ship-notes-first-run.json --dry-run
```

`--dry-run` is required. `--publish`, `--share`, `--send`, `--post`, `--merge`, and `--ready` are refused. `--out note.md` only writes a local file. `approval` stays `null` (Pending) until the input records the reviewer (`Ben` or `Ray`), a destination name, and the UTC time. Those fields record the decision; the command still does not share the note.

Each `shipped` entry needs `change`, `page`, `pr`, `deployment`, `sha`, `verified_utc`, and `live_check`. The page is `https://wharfmeetings.com` or `https://wharf-delta.vercel.app`. The deployment link is either `https://vercel.com/wharf1/wharf/<deployment-id>` (the link shape from the Vercel GitHub integration) or a `https://vercel.com/.../wharf/.../deployments/...` link. Staging and preview URLs are refused. An empty `shipped` list says nothing customer-facing shipped. Internal work goes in `behind_the_scenes`.

URL-shape validation does not prove the deployment's Production target or its live SHA. A matching link only shows the URL looks like a wharf deployment. A person still checks the production project, the target, and the live commit before the change is called shipped.

## Copy for each week

- **Week ending:** YYYY-MM-DD
- **Shipped:** User-visible change, live page, PR, deployment link, exact SHA, verified UTC time, live check.
- **Behind the scenes:** Internal change and verification, if useful.
- **Not shipped / follow-ups:** Relevant exclusions, blockers, and owners.
- **Approval (internal only):** Pending, or reviewer, approved version and destination, UTC time.
