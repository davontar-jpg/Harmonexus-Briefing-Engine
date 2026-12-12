# WEI-003 — Weekly Extreme Intelligence in V6

The V6 candidate renders verified weekly high and low timing inside the existing instrument workspace. No scoring, operational price series, workbook writes, scheduler, alert configuration, or delivery paths were changed. The separate Executive Briefing V2 renderer is verified in no-send mode; the independent watch dispatcher remains disabled.

## Silver: 52 completed trading weeks through December 11, 2026

| Extreme | Most frequent weekday | Leading hour on that weekday, ET | Weekday / joint occurrence |
| --- | --- | --- | --- |
| Weekly high | Friday | 10:00–11:00 and 16:00–17:00 (tie) | 13/52 (25.0%); 3/52 (5.8%) for each hour |
| Weekly low | Friday | 16:00–17:00 | 13/52 (25.0%); 3/52 (5.8%) |

The strongest individual joint hour across all weekdays is Sunday 18:00–19:00 ET (4/52 highs, 6/52 lows); it is not the leading weekday. Broader Friday spans were 07:00–11:00 for highs (5/52) and 13:00–17:00 for lows (7/52). Sunday led highs over both 13 and 26 weeks; Friday led lows over 13, 26 and 52 weeks. Restricting the same provider's annual sample to 43 ordinary schedules moves the leading high weekday to Wednesday. These are observations, not validated forecasts. The first dated reference for the reviewed cutoff is Sunday, December 13 at 18:00–19:00 ET; the next verified U.S. catalyst is [PPI on December 15 at 08:30 ET](https://www.bls.gov/schedule/2026/12_sched_list.htm).

The separate long-term XAGUSD bid series has 280 eligible of 561 elapsed weeks across its displayed bounds. Its leading weekdays were also Friday, but the leading hours on Friday were 08:00–09:00 ET for highs (17/280) and 10:00–11:00 ET for lows (12/280). Only this archive supports the quarter-hour and half-hour displays. No observations were interpolated, and H1 identifies the candle interval, not the extreme's exact minute. The quarter-hour map does not reuse the current-year H1 sample. Calendar gaps and cells without verified exposure are blank; a counted open slot with no event is zero. Counts shown on the chart, in the pixel-independent inspector, and in summaries all use the same canonical publication.

## Coverage and the evidence boundary

All 19 scored instruments and six references remain in the navigation and directory. Fifteen have a dated timing cohort, including seven that are expressly separate reference/CFD contexts:

- **Primary history:** XAGUSD, GOLD, EURUSD, GBPUSD, GBPJPY, EURJPY, USDJPY, and USDDKK. Each has 52/52 recent eligible weeks. The new FX and gold series have 104/104 in separate two-year views; Silver retains its original independent 280-week archive.
- **Reference FX quote observations only:** EURGBP, EURCHF, EURAUD, USDCAD. They are not the registered central-bank fixing or average. All have 52/52 recent weeks; EURCHF has 103/104 over two years (one irreconcilable opening hour withheld), and the other three have 104/104.
- **Index CFD quote observations only:** NAS100 52/52, US30 51/52, SPX500 51/52. An independent Forexite sample corroborates timing on 44–45 overlapping weeks per instrument. No verified cash-index timing or dated watch is offered from these quotes.
- **No qualifying cohort:** RUSSELL2000, DXY, COPPER, PLATINUM, US2Y, US5Y, US10Y, US30Y, DE10Y, and USCRUDEFP. Daily benchmarks, modeled yields and monthly surveys cannot establish intraday timing. No substitute was silently inserted. See the [non-FX source and rights audit](WEI_003_NON_FX_SOURCE_VALIDATION.md).

The same-provider FXOpen reconciliation uses the independently returned H1/D1/W1 OHLC, expected native quote hours, individually verified holiday hours, and closed weeks only. Separate Forexite aggregates in Supporting Research are corroboration, not spliced observations. `context_only` and partial, stale or point-in-time-unavailable records never schedule a dated watch. The watch directory reports descriptive clock states, not a current extreme or a venue-schedule guarantee.

## Reproduce and verify

1. Capture native H1/D1/W1 by documented source, with `tools/fetch_wei_fxopen_universe.py` and `tools/build_wei_nonfx_cohorts.py`. Build and corroborate with `tools/build_wei_fxopen_universe.py`, `tools/check_wei_forexite_universe.py`, and `tools/check_wei_index_cfd_overlap.py`. Use the existing WEI-002-R Silver ledger/recovery tools rather than repeating older Silver research. The collectors are explicit local commands. They are not new background infrastructure.
2. `tools/build_wei_publication.py --help` lists the three required pre-existing Silver/legacy inputs, supplemental cohort packets, and optional corroboration packets. Keep every raw/provider packet and operational manifest in ignored `.secrets/`. Only `data/research/weekly-extreme-intelligence.json`, a price-free dated aggregate with provenance, belongs in the candidate.
3. To preview the real Executive Briefing formatter, emit `--briefing-preview <new ignored JSON> --as-of <timezone-aware cutoff>` and pass it to `tools/preview-executive-briefing.mjs` in the isolated `codex/wei-003-briefing` source mirror. Do not call a live send function. The projection is generated, never hand-entered. In the authorized read-only validation against published runtime `HEL-035:2026-12-12T04:45:56.329Z`, Telegram tactical (1,377 chars) and full email (4,429 chars) both contained the same four lines, and concise Telegram (2,023 chars) was unchanged. Removing the added sections reproduced the baseline byte-for-byte. No trigger, destination, credentials or Apps Script deployment were touched.
4. Start the actual `app.py` Streamlit entry on loopback; on this Windows host the verified endpoint was IPv6 `http://[::1]:8767/?view=instrument&instrument=XAGUSD`. The browser loaded real WEI aggregates without a configured workbook for that preview. Desktop and 390px mobile widths were verified, including collapsed evidence, period/side/resolution controls, exact-cell zero/unavailable behavior, all 25 links, the disabled watch timeline and EURUSD navigation. The desktop, mobile, heatmap, directory and watch captures are outside Git in the workspace `review-wei-003` folder.

No positive historical frequencies are a promise of future occurrence. Retain the current deployed data sources and no-send safeguards. Weekly maintenance can reuse the closed-week acquisition commands with native quote parity and quarantine any newly unmatched weeks; no notification dispatcher or automatic production acquisition was enabled by this phase.
