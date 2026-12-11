# V6.0.0 production acceptance and rollback

## Release shape

Use the same Streamlit Community Cloud application and `app.py` entry point. Open `?view=command` (or the V6 link from the legacy sidebar) for the new terminal. The bare URL and `?terminal=legacy` retain the previous dashboard, including its operations views. Hosted entry disables local fixture and private-owner launch flags. It uses the existing read-only Google Sheets configuration. No new app, permissions, credential, provider subscription, scheduled job, or Apps Script deployment is needed.

Before merging, verify the management console names the intended repository, `main`, and `app.py`; confirm the current app is healthy and permission scope is unchanged. Require passing GitHub CI at the exact PR head, which is not enforced automatically by branch rules. Keep the legacy URL as the immediate operator fallback. If necessary, revert the merge through the normal PR workflow; do not edit the workbook, triggers, or permissions. `HBE_V6_DISABLED=1` is an optional process-side emergency switch, not required for ordinary operation.

## Acceptance evidence

| Gate | Observed result |
|---|---|
| Baseline | Remote default branch `main` at `3f9aada648a2a6dbb00a7c6d854345e444624a80`. Existing private app awoke and rendered LIVE SHEETS / V5. Management role and deployed branch still require a signed-in Cloud owner view. |
| Candidate | Same `app.py` loaded against the authorized real workbook on loopback. The Global Command Center matched the published shared model and retained 19 rows; reference workspaces are distinct from model rankings. Charts, download controls, Silver tabs, archive search and the historical download rendered. Dated stale readings remained labeled, not synthesized. |
| Viewports | Observed 1920×1080, 1440×900, 1366×768 and 390×844 with no outer page overflow or Streamlit exception; actual browser captures are held outside Git. This is candidate verification, not a deployed V6 screenshot. |
| Local repeatable validation | `python -B tools/verify_v6_candidate.py`: 42 checks, all 25 direct routes, normalized/signed score parity, missing/failed evidence states and private route disabled. Fixture first render 1.39 s; in-session navigation p95 42.9 ms; process working-set peak 152.6 MiB. These are local AppTest results, not Cloud measurements. Real-data browser observation: Silver navigation ~535 ms and five Silver tabs ~339–418 ms in one warm session. |
| Regression | 349 Python tests + 6 subtests; 43 JavaScript tests; 12-module Apps Script syntax/build; Python compilation; bundled legacy workbook validation. No scheduled send, provider mutation or trigger test was run in production. |
| Briefing continuity | Existing approved Apps Script source rendered the current workbook through the established no-send preview. Telegram Edition I 2,017, Edition II 1,266, email 4,398 UTF-16 units; Edition II and email retain daily/weekly/monthly, bullish/bearish references, and interpretation. Delivery was explicitly suppressed. These are not delivery receipts. |
| Archive and owner boundary | Actual workbook replay: 47/47 sampled dated score rows across 19 symbols, duplicate-safe round-trip and export parity. No raw notifications or market data published; private owner data is local-only, authenticated, separately retained, and excluded from hosting and downloads. |

## Operator documentation

- [Instrument registry and canonical authority](V6_CHARACTER_01_FOUNDATION.md)
- [Instrument and Silver analytical workspaces](V6_CHARACTER_03_WORKSPACES.md)
- [Global discovery and comparison](V6_CHARACTER_05_GLOBAL_DISCOVERY.md)
- [Six-reference universe, licensing and zero recurring access cost](V6_CHARACTER_06_MARKET_ACQUISITION.md)
- [Archive coverage, retention, CIO authorization, and exports](V6_CHARACTER_07_CIO_ARCHIVE.md)

After CI and merge, verify the Cloud rebuild at the merged SHA, then verify the actual authorized URL at desktop and 390×844. Release remains pending until that deployed verification is observed. A sign-in redirect alone is not proof of application failure or success.
