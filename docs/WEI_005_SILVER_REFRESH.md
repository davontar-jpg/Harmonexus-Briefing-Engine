# WEI-005 — Incremental Silver research refresh

As of December 14, 2026, Silver’s most recent closed FXOpen week is **December 11**. The approved 52-week archive already includes it. The first ordinary acquisition cycle can process the **December 18** close after six hours of settlement time. The baseline archive, its independent comparison sample, and all other instruments remain intact.

## Schedule and run

Use the existing checkout with its ignored private WEI-002-R seed. No account/API key is needed for the established public FXOpen quote endpoint. Do not copy the seed or native quote responses onto a hosted runner or into Git. This command can run once a week on the owner-controlled research workstation, for example **Saturday 09:00 America/New_York**. Use the exact tested Python runtime, the checkout as the task working directory, and single-instance task settings. Enable missed-start catch-up if the workstation sleeps. A successful task run can legitimately do nothing when no new week is ready.

```powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
& $py -B tools/refresh_wei_silver_incremental.py --fetch-new --ordinary-only
```

For a read-only status check, omit both flags. A fully verified ordinary new week takes four small documented requests (symbol plus native H1/D1/W1) on its first pass, not a year-size request. Existing immutable capture files may be reused after validation. No data is refreshed or recomputed during an actual Telegram dispatch.

The routine returns a JSON summary with `latest_closed`, `latest_settled`, `private_verified_through`, `public_through`, `new_weeks`, and `missing_weeks`. Nonzero exit means hold the previous publication and check the provider/session or archive issue. No closures are inferred from gaps. The ordinary mode stops on federal, Christmas/New Year, Good Friday/Easter Monday, and selected UK holiday risks. For an exception, first integrate a dated **FXOpen** bulletin for each affected date in the provider calendar, then use `--fetch-new --session-reviewed-through YYYY-MM-DD` in a reviewed one-off run. A US cash exchange calendar is not evidence of Silver broker hours. Earlier missing weeks cannot be skipped or replaced by older ones.

## Files and publication gate

- Seed: the already approved `.secrets/wei-002/wei-002-r-silver-v3-2026-12-11.json`. Its content hash anchors the production Silver artifact to the private research chain.
- Native weekly source cache: `.secrets/wei-002/fxopen/incremental-wei-005/`, retaining per-file provider request identities and hashes.
- Append-only weekly records and price-free release candidates: `.secrets/wei-005/silver/ledger/` and `.secrets/wei-005/silver/candidates/`. Each record links to the previous digest, distinguishes capture/validation time, and is never silently rewritten.
- Public candidate regenerates 13/26/52 from verified closed-week evidence, preserves the 280 eligible old archive weeks and all other sources, and dates the original independent corroboration sample separately. It **does not** include weekly price or raw OHLC. Maintain current official event context via an independently verified ignored event list supplied with `--calendar`; it must satisfy the existing BLS, Fed or BEA evidence gate. A still-future previously verified event may carry forward within its reviewed horizon.
- The research task does **not** edit the tracked `data/research/weekly-extreme-intelligence.json`, Git, Google Sheets, Apps Script, dispatch preferences, or the Telegram/email path. For a release, compare the candidate to canonical, run regression and source-parity checks, then synchronize website and both Apps Script projections through the established controlled release. The dispatcher’s publication expiry and receipt state stay separate; a successful research acquisition is not a live publication.
