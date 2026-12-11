# WEI-001 · Historical weekly extreme discovery

This is an offline research layer, based on the published V6 `main` release at `850a7608086c5c77f98876b83ed34de2e89b65dd`. It does not change the 19 scored instruments, six reference-only workspaces, live data freshness, scoring, dashboards, workbook data, or notification decisions. See the [instrument coverage and source inventory](WEI_001_SOURCE_INVENTORY.md) for each canonical instrument and its source-specific eligibility gaps.

## Eligibility and interpretation

1. A study binds one exact instrument, provider, price side, quote basis, and source resolution. The first adapter reads only EV Trading Labs’ **Dukascopy-derived XAGUSD spot bid M5** archive; the additional sources in the store are not fallback or gap fills. The input bar timestamp is UTC candle open. The stored weekly price levels are bid OHLC, not fills, executable prices, order-book observations, or exchange-wide extremes.
2. Build the provider’s half-open UTC session grid from its local time convention before looking at prices. Silver’s recurring grid is five 18:00–17:00 ET intervals, with Sunday evening reopening assigned to Monday’s trading date. New York DST determines the UTC offset. Other instruments need their own plan; neither Friday nor a Monday–Friday grid is a generic runtime assumption. Regional session tags for Silver use the existing Silver classifier at the candle open, not an assertion about a venue’s trading state.
3. The official recurring Silver schedule is **not** an exact dated holiday archive. The opt-in risk screen excludes potentially affected weeks using the broker’s broad U.S. holiday restriction, OPM nationwide observed dates, and dated Dukascopy notices. Those exclusions are `unverified_calendar`, not inferred holidays or shortened-session observations. Admit a shortened week only with exact, dated same-provider intervals and a fully observed grid; tabulate it separately.
4. A week counts only after the provider’s scheduled close and when every required native bar is valid. Missing bars, unresolved historical boundaries, and known conflicts never create a research observation. Extra candles in the session grid or adjacent to its edges are not silently trimmed to make a week pass. Exact duplicates count as one bar; conflicting prices for the same UTC open, invalid OHLC, and off-grid candles quarantine affected weeks. No interpolation or synthetic OHLC.
5. Store the first and last native candle of each high or low, the tie count, candle UTC span, ET open, Eastern calendar day, and provider trading date independently. First occurrence is primary; last occurrence is a separate sensitivity distribution. A candle window is not an exact trade timestamp. H1 reports its actual ET open (including a :30 start, if verified) and no quarter-hour timing. In M1/M5/M15, each qualifying bar is contained in its reported ET quarter-hour. A verified partial final H1 bar needs a source-specific adapter; this one does not invent it.
6. Each lookback uses **elapsed completed provider weeks** as of the cutoff, not the last N eligible observations. Other adapters must supply consecutive plans through the cutoff, including the last elapsed week even if their candle archive ends earlier. An empty or rejected recent week remains in the horizon. Report actual `n`, coverage exclusions, and each high/low weekday, hour, and joint distribution. Tied top buckets are not a unique mode. Counts below 26 are monitoring-only; higher counts are still descriptive, not significance tests or forecasts. Do not create a joint timing claim from separate weekday and time modes.
7. Optional point-in-time events use existing `TemporalEvent` inputs, bound to the instrument, due inside the week, and known no later than the scheduled event time. `null` means real archived event coverage was not supplied; an empty list means no qualifying event in the supplied set. No older event history was inferred from the current economic calendar for this replay.

## Reproducible offline replay

From the isolated worktree, point to the existing closed, private Silver SQLite archive and choose an unused ignored output directory:

```powershell
python -B tools/build_weekly_extremes.py --archive <private-silver-sqlite> `
  --as-of 2026-12-11T22:05:00Z --output .secrets/wei-001/replay-validated-2026-12-11-copy `
  --verify-source-archives
```

Original annual gzip files must be beside the SQLite snapshot for `--verify-source-archives`. The command writes `weekly-extremes.json`, never updates the archive or calls a provider, and refuses to overwrite an existing report. The validated local artifact is in `.secrets/wei-001/replay-validated-2026-12-11/`. The ledger preserves provider fingerprints, immutable source-import records, normalized candle coverage, exactly which weeks were rejected, full weekly price rows, first/last counts, and each retained distribution. Do not commit the ledger, raw candle files, database, or archive paths. This historical replay applies an as-of cutoff to candle closes; it does not claim Harmonexus had the archive at those historical timestamps.

For release review, six qualifying weeks were checked independently against SQLite and the original annual archives: weekly extremes and opening/closing prices, first/last extreme timestamps, tie counts, and exact bar counts all matched. All 11 source archive hashes matched the private import ledger. An independent check of the weeks ending March 8 and November 8, 2024 found exactly 1,380 M5 candles each. The March 8 week’s high was in the Friday 08:40 ET candle and low in the Monday 00:50 ET candle; the November 8 week’s high was in the Tuesday 09:35 ET candle and low in the Wednesday 09:35 ET candle. Those are historical bid-candle windows, not publication of underlying prices.

## Silver replay results · as of December 11, 2026, 5:05 p.m. ET

The validated archive contains **778,441 M5 bid candles**. Out of 624 elapsed week plans, **280 regular weeks qualified**; 156 had incomplete coverage, 38 had no observations, and 150 had unverified calendar risk. No shortened week qualified. The latest accepted bar closed December 31, 2025 at 5:00 p.m. ET; the latest *qualifying week* ended October 3, 2025. Neither is current market freshness.

| Elapsed weeks | 4 | 8 | 13 | 26 | 52 | 104 | 156 | 260 | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Eligible regular `n` | 0 | 0 | 0 | 0 | 0 | 24 | 55 | 116 | 280 |

The most frequent *observed joint* hour was Sunday 18:00–19:00 ET (Monday’s trading session) for both highs **20/280 (7.1%)** and lows **21/280 (7.5%)**. The 18:00–18:15 ET Sunday quarter-hour led as well: highs **12/280 (4.3%)**, lows **17/280 (6.1%)**. Under last-occurrence sensitivity, the leading hourly counts did not change, and the low quarter-hour dropped to **16/280 (5.7%)**. Ties occurred in 19 high weeks and 17 low weeks. These are weakly concentrated archive modes; they do not establish a current, causal, or predictive weekly pattern. In particular, the reopen and selection of fully observed weeks can affect historical comparisons.

## Publication boundary

This phase does not make any WEI result live or eligible for automated instrument prioritization, scores, alerts, trading, or external republication. The newer HistData M1 archive did not provide a verified complete-week extension, the GetData evaluation sample was not adopted, and the older H1 owner exports have outstanding exact-source calendar and machine-use gates for this use. Those series are not spliced into Silver. For other instruments, the inventory identifies concrete no-cost candidates, but no independent complete-week claims are made without the required rights and validation. Exact historical holiday hours and complete historical event coverage remain gaps.

Local regression passed: 378 Python tests and 8 subtests, 43 JavaScript tests, Python compilation, and Apps Script syntax/build. The replay verified original sources without writing to the archive or consulting live providers. No live notifications, workbook writes, production deploys, or trigger changes were performed.
