# Harmonexus · XAGUSD weekly extreme intelligence

For the recovered and verified recent year, see [WEI-002-R Silver recovery](WEI_002_R_SILVER_RECOVERY.md). This file records the prior evidence boundary.

**December 11, 2026 · America/New_York. Historical description is ready; recent final extremes and independent chart verification are not complete.**

| Question | Weekly high | Weekly low |
| --- | --- | --- |
| Most frequent Eastern calendar day | Friday, 85/280 (30.4%) | Friday, 64/280 (22.9%); Monday close behind, 59/280 (21.1%) |
| Leading hour within Friday | 08:00–09:00: 17/85 Friday highs (20.0%); 17/280 of all weeks (6.1%) | 10:00–11:00: 12/64 Friday lows (18.8%); 12/280 of all weeks (4.3%) |
| Broad Friday cluster | 08:00–12:00: 44/280 (15.7%); 44/85 Friday highs (51.8%) | 09:00–13:00: 33/280 (11.8%); 33/64 Friday lows (51.6%) |
| Largest independent hour across all days | Sunday 18:00–19:00, 20/280 (7.1%) | Sunday 18:00–19:00, 21/280 (7.5%) |

Additional reference: Friday’s leading high half-hour was 08:30–09:00 (13/280); 08:30–08:45 had seven highs and is not a robust precision claim. Friday’s low half-hour was 10:30–11:00 (8/280); five Friday quarter-hours tied, so no one is promoted. Combining the disjoint Sunday reopen and respective Friday hourly clusters covers 37 high weeks (13.2%) and 33 low weeks (11.8%). Thursday 08:00–09:00 was another low cell (10/280, tied with Sunday 21:00–22:00), not a separately validated forward tendency.

**Next historical references:** Sunday, December 13, 18:00–19:00 ET is the next revisit of the standalone hour. For the leading calendar day, Friday, December 18 is 08:00–09:00 ET for the high and 10:00–11:00 ET for the low. None is an operational watch or prediction. **Catalyst:** U.S. PPI Tuesday, December 15 at 08:30 ET ([BLS calendar](https://www.bls.gov/schedule/2026/12_sched_list.htm)); then November PCE and Q3 GDP on December 23 at 08:30 ET ([BEA calendar](https://www.bea.gov/news/schedule/)). These are verified schedules, not studied causal effects. An earlier provisional extreme can be exceeded after an event; no event-based probability is promised.

## What changed recently

- The separately recovered [HistData](https://www.histdata.com/f-a-q/data-files-detailed-specification/) spot archive adds December 2025–February 2026 originals and was rechecked through the latest public November file. In total it has **337,716 nonconflicting M1 bid observations** from Dec 1, 2025 to Nov 13, 2026. No authorized December 2026 file was returned, and the refreshed November file matched the old digest exactly.
- Within the latest 52 elapsed weeks, **14** HistData weeks show quotes in every one of the 115 reference-grid hours, **13** have at least 45 observed minutes in each hour, and **none** cover every expected minute. Among those 13 partially observed weeks, the highest *observed* price was most often on Wednesday (5/13) and the lowest on Friday (4/13), with no single leading hour within either day. After removing the three weeks with quarantined minutes, Wednesday still led for observed highs (3/10); Thursday and Sunday tied for observed lows (three each) ahead of Friday (2/10). The comparison to the older Friday-high mode is a lead to verify, not evidence of a true regime change; prices in missing minutes could change either extreme. Only three exploratory weeks qualified for that coverage screen in each of the trailing 13- and 26-week horizons.
- In the verified Dukascopy archive there are **0** final extreme observations in 13, 26, or 52 elapsed weeks and **24 / 55 / 116** in 104 / 156 / 260 weeks. The highest-frequency day for highs in those larger windows remains Friday; lows favor Monday in all three. That makes the slight all-archive Friday advantage for lows unstable. The latest verified week is October 3, 2025; October 2025 cannot be described as today’s market.

## Why Sunday showed up

Sunday is a valid Eastern calendar label for the reopen; 20 high and 21 low weeks were found in its first hour. Every one was a Monday **provider trading date**. At the first M5 candle alone there were 10 highs and 13 lows. The first-versus-last choice did not change the hourly totals, and the concentration is present during both EDT and EST. For adjacent qualifying weeks where a prior close is available, 12/15 reopen highs had an upward opening gap; only 6/16 reopen lows had a downward gap. Gap behavior therefore supports a reopen explanation more strongly for the highs, not for all extremes. No comparable synchronized ask or independent full-week quoted series was available to isolate a bid/spread effect. The data exclude weeks for unknown calendar and incomplete coverage, so a selection effect cannot be ruled out. This is a real *hourly-cell* concentration in the selected cohort, not the dominant calendar weekday. If reporting **trading** days instead, Monday holds 95/280 lows and Friday 89/280 highs; those are different labels, not corrections to ET weekdays.

## Validation and provenance

- The price ledger and source checks from [WEI-001](WEI_001_CHAR01_FOUNDATION.md) were reused without changing its archive or qualification. For the 168/112 chronological split, windows selected on training were evaluated once on the later holdout against uniform **open-time** exposure, with ten planned tests adjusted as a family. Friday 08:00–09:00 had 9/46 Friday highs on holdout (adjusted p≈.013); the four-hour Friday high span passed too. Both Sunday reopen tests passed this limited screen, but the Friday low hour did not. Exposure is not a volatility-, trend-, or outcome-adjusted benchmark; these are not validated forecast windows. Supporting output includes wider windows, joint versus conditional rates, observed exposure, failed screens, and regime groups. Same-week direction/range are retrospective; the previous-week grouping uses only an immediately prior qualified close. None feeds signals.
- TradingView authenticated layout identified `OANDA:XAGUSD` and displayed the H1 and weekly chart. Its Basic plan refused the export (“Upgrade your plan to export”), the native test indicator (both normal indicator slots occupied), and a scratch layout (one saved layout limit). Autosave was on. No existing indicator, draft script, alert, or saved chart configuration was replaced; the chart interval was restored. No same-feed chart-to-ledger comparison was confirmed. WEI-001’s six original-candle checks are not a substitute for this independent chart gate. See the [native Pine verification tool](WEI_002_TRADINGVIEW_NATIVE.md).
- The recovered July Silver Gauges archive called its `SI=F`/`CMX` inputs “spot” in output metadata; that is continuous COMEX futures. The connected Harmonexus parallel workbook’s older Silver Friday-high result (33.5% of 179 reported weeks) independently identifies its source as `COMEX_DL_SI1!`, so it is also not spot evidence. The checked workbook headers contain timings and factors rather than a recent native OHLC ledger. Older owner H1 exports stop in June 2026, and their machine-use/schedule provenance remains unresolved. Exness’s official archive required a non-U.S.-residency attestation; no attestation was made. Dukascopy’s public historical export widget reported unavailable, and bounded direct legacy inquiries returned HTTP 429; the official S3 alternative is requester-pays. No provider gate was bypassed and no cost was incurred.
- No historical CPI/PPI/PCE/payroll/FOMC/GDP effect is published without a verified event join and sufficient paired spot weeks. No other instrument has been promoted or given copied Silver patterns.

## Reproduce and integrate

From the isolated worktree, supply the validated WEI-001 JSON ledger and two existing private HistData archive directories. Use a fresh output filename:

```powershell
python -B tools/build_wei_silver_intelligence.py `
  --ledger .secrets/wei-001/replay-validated-2026-12-11/weekly-extremes.json `
  --histdata <private-histdata-archive-directory> --histdata .secrets/wei-002/histdata `
  --calendar data/research/wei-002-calendar-2026-12-11.json `
  --report-as-of 2026-12-11T22:46:00Z `
  --output .secrets/wei-002/silver-weekly-intelligence-replay.json
```

The versioned `harmonexus.wei.silver.v2` packet lives locally at `.secrets/wei-002/xagusd-weekly-extremes-v2-2026-12-11.json`. It contains a separate, narrow `operator_view` (`harmonexus.wei.silver.operator.v1`) with derived counts and schedule references, no raw prices or archive paths. Future V6 work should consume the narrow view, not the private challenger ledger, and must respect its evidence and notification status. The as-of archive cutoff and calendar verification timestamp are distinct. The package changes neither current briefing delivery nor scoring, ingestion, or the live dashboard. The next external gate is a free indicator slot on the existing OANDA chart (or independently permitted same-feed intraday history). A free slot enables native verification of the available chart history; it does not increase Basic’s H1 bar depth.

Local validation: 385 Python tests and 8 subtests, 43 JavaScript tests, Python compilation, and Apps Script syntax/build passed. The actual archive replay and official-calendar checks ran; Pine execution and chart-to-ledger verification remain unconfirmed.
