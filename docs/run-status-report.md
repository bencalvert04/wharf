# Factory run status

Local record of one factory attempt. Fill it in by hand or with the helper below. Keep the report local; the factory does not post it. Retry and stop rules are in the [software factory runbook](software-factory.md).

- **Issue:** `https://github.com/bencalvert04/wharf/issues/N`
- **Worker run:** `none`, or `https://cursor.com/agents/…`, or `https://github.com/bencalvert04/wharf/actions/runs/N`
- **Draft PR:** `none`, or `https://github.com/bencalvert04/wharf/pull/N`
- **Checks:** each command and its result (`pass`, `fail`, `pending`, or `skipped`), or not run
- **Blockers:** `None`, or one short line each
- **Cost:** `not measured`, or a measured figure such as `$1.20 USD` or `1200 tokens` (no account or credential detail)

## Filled example

    # Factory run status

    Local report. This command did not post it.

    - **Issue:** https://github.com/bencalvert04/wharf/issues/71
    - **Worker run:** none
    - **Draft PR:** none
    - **Checks:**
      - `npm test`: pending
      - `npm run typecheck`: pending
      - `npm run build`: pending
    - **Blockers:** None
    - **Cost:** not measured

## Helper

```sh
python3 scripts/factory/status_report.py --input scripts/factory/fixtures/run-status-example.json
```

The helper prints the report. `--out report.md` also writes that file on this machine. `--publish`, `--share`, `--send`, `--post`, `--merge`, and `--ready` are refused.

`status.json` fields: `issue`, `worker_run`, `draft_pr`, `checks` (objects with `name`, `result`, and optional `detail`), `blockers` (a list of strings), and optional `cost`.
