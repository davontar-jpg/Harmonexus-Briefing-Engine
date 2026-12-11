# V6 Character 06: market-universe acquisition

## What is published

The opt-in V6 terminal adds six **partially operational reference workspaces**. The score registry still has 19 instruments. Additions do not participate in scoring, notifications, trade execution, the canonical briefing, or conviction rankings.

| Reference | Primary data | Seed captured | Most recent observation | Cost |
|---|---|---|---|---:|
| EURGBP, EURCHF, EURAUD | [ECB EXR](https://data.ecb.europa.eu/help/api/data). GBP, CHF and AUD per EUR, indicative daily references | 1,285 per pair, from 2021-12-07 | 2026-12-11 | $0 |
| USDCAD | [Bank of Canada Valet](https://www.bankofcanada.ca/valet-api-how-to/). CAD per USD, daily indicative average | 1,248 from 2021-12-07 | 2026-12-10 | $0 |
| DE10Y | [Deutsche Bundesbank](https://www.bundesbank.de/en/statistics/money-and-capital-markets/interest-rates-and-yields/daily-yields-of-current-federal-securities-772220). Daily current-issue nominal yield, not constant maturity | 1,278 from 2021-12-07 | 2026-12-11 | $0 |
| USCRUDEFP | [EIA Petroleum Marketing Monthly](https://www.eia.gov/petroleum/marketing/monthly/). Monthly national first-purchase survey in USD/bbl, not a spot or futures quote | 58 monthly periods from 2021-12 | 2026-09, corroborated by the 2026-12-01 release | $0 |

See [candidate triage](V6_CHARACTER_06_CANDIDATES.md) for breadth, tested but excluded series, source rights, and next priorities. Actual historical responses are not an uptime guarantee and no numeric request limit is assumed. All four providers were acquired through public HTTPS without new credentials, accounts, or paid plans.

In the V6 terminal, open **Independent references** in the directory or **Research & Data Observatory → Acquisition ledger**. Direct instrument links and Quick Search work. **Opportunity Radar** lists these references separately below the ranked model readings. Standalone workspaces show source and product, latest dated level, publication freshness, same-series changes, reference-level span, and a 24-month chart. Daily-derived monthly means are explicitly labeled and non-observations are not filled. The monthly survey uses the original values. No intraday range, trend-preservation, event-conditioned or directional reading is inferred.

## Acquire and maintain

Run from the isolated V6 checkout:

```powershell
python -m hbe_v6.acquisition_refresh --check
python -m hbe_v6.acquisition_refresh --refresh
python -m streamlit run v6_terminal.py -- --fixture
```

- `--check` validates the published artifact without provider calls. `--refresh` is the explicit operator workflow: make one bounded ECB request for three rates, one BoC and one Bundesbank request, and one small EIA historical-table request when due. The daily routes use a 23-hour success cache and a 21-calendar-day correction overlap. The monthly EIA route permits one check per 14 days and reconciles its five-year window because the publisher revises historical estimates. No UI action or production scheduler invokes this workflow.
- Failed providers retain the previous validated data and get independent backoff. They do not block other providers. A stale observation is labeled historical based on its observation date regardless of request success; failed refreshes are separately indicated. After a concrete operator correction, the optional `--refresh --retry-source BUNDESBANK` (or another named failed provider) performs a targeted retry only. A corrected Bundesbank response used the official vendor CSV media type; no other providers were retried in that recovery.
- The private research archive is a Git-ignored SQLite database under `.secrets/market-universe/`, initialized with 6,439 distinct dated observations. It preserves exact decimal values, instrument, provider, series, units, frequency, methodology and observed revisions. Repeat values do not grow the archive. Source identity changes fail closed rather than mixing providers or instruments. Protect the local archive with operator file permissions and backups. It is not accessed by Streamlit and should not be distributed.
- The operational fetch ledger and cache are internal; the repository publication contains bounded latest levels, changes, metadata and at most 24 monthly observations/aggregates per instrument. It contains no daily data dump, credential, private path or data export endpoint. This is the only reference artifact served by V6. Empty or invalid publications do not create empty reference workspaces.
- The production XAGUSD biquote rolling archive remains at the existing 31-day boundary. No biquote, broker or TradingView raw archive was ingested or expanded. Keep that boundary until source lineage and each upstream storage/display entitlement are expressly cleared.

## Verification

Actual HTTPS acquisition and offline replay qualified all six workspaces. A repeat refresh on the same day used all four caches and did not call a provider. The six workspace routes rendered with their own chart and unscored state in Streamlit tests; browser smoke verified the ledger on desktop, its DE10Y link, and the DE10Y chart and energy-survey search at 390px without page overflow. The release suite passed 304 Python tests plus 6 subtests, 43 JavaScript tests, Apps Script syntax/build, Python compilation of 55 files, and `git diff --check`.

Nothing was published to the production Streamlit deployment, Google Sheet, Apps Script, or GitHub in this phase. Reverting the Character 06 commit removes the new presentation and local publication without changing core scores or touching the private archive.
