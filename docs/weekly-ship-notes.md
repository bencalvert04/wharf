# Weekly Wharf ship notes

Make a private draft each week, covering the period since the last approved note. No automatic publishing.

1. Collect successful deployments for the `wharf` production project, the exact commit SHA, the UTC completion time, and the production alias or live feature evidence. Never substitute a staging job, PR preview, green CI, or a merge. Verify that the PR commit is included in the production SHA and that the relevant route or feature is live. If rollout or flags cannot be verified, keep the change out of **Shipped**.
2. Separate customer-facing changes from internal CI or tooling. Put unverified work under **Not shipped** only if the reviewer needs it. Passing fixtures do not prove a live Slack installation or booking.
3. Give Ben or Ray the private draft and evidence links. Record approval of the exact text and intended destination. Do not publish without approval. If nothing customer-facing shipped, say so.

## Copy for each week

- **Week ending:** YYYY-MM-DD
- **Shipped:** User-visible change, live page, PR, deployment link, exact SHA, verified UTC time, live check.
- **Behind the scenes:** Internal change and verification, if useful.
- **Not shipped / follow-ups:** Relevant exclusions, blockers, and owners.
- **Approval (internal only):** Pending, or reviewer, approved version and destination, UTC time.
