# WEI-002-R · Independent Forexite timing cross-check

This is a second spot-provider check, not a substitute for the FXOpen 52-week cohort. The replay makes no market requests, never stitches providers, and does not change or qualify an incomplete week.

- The [Forexite daily MetaStock archive](https://www.forexite.com/free_forex_quotes/forex_history_arhiv.html) yielded **311 of 312** published Sunday–Friday ZIPs for December 14, 2025–December 11, 2026, with **371,743 native XAGUSD M1 rows** and no conflicting or duplicate timestamps. The sole failed day (November 13, 2026) returned HTTP 404, including the two separately listed ProSuite formats. The source manifest records the exact published source URL and SHA-256 of every recovered ZIP. Both manifest hashes are retained in the offline output, which fails if an input file does not match its recorded hash or schema.
- Forexite's [MetaStock clock documentation](https://www.forexite.com/free_forex_quotes/forex_history.html) defines its `GMT+1` abbreviation as **CET/CEST**, not a fixed offset. The [standard week](https://mini.forexite.com/en/conditions.html) is Sunday 23:00 to Friday 23:00 in that clock. Observed rollover boundaries verify minute-end labels (Sunday first stamp 23:01; its next-day 00:00 end stamp followed by Monday's 00:01). The replay converts minute ends to UTC bar starts before labeling Eastern date and hour. U.S./European DST differences can shift the displayed Eastern open or close by one hour.
- The 52-week ledger retains missing intervals, dates, conflicts, and preliminary extrema for audit. No Forexite week is promoted to a full-week observation. In **23** weeks all interior minutes were present but the terminal minute ending at nominal Friday close was absent. Other weeks lack additional interior data, often the first Sunday hour. These omissions are not presumed to be verified venue holidays. Forexite's separately published native H1/W1 chart images returned HTTP 403, and its separate ZIP table for hourly/daily data ends in 2014. Six representative weekly prices, times, and tie counts were independently recomputed from the raw ZIPs with .NET; this checks extraction, not unobserved market hours.

| Agreement with the FXOpen H1 extreme | Weekly highs | Weekly lows |
| --- | ---: | ---: |
| Same Eastern hourly window | 20/23 | 19/23 |
| Within one clock hour | 21/23 | 21/23 |
| Same Eastern calendar date | 22/23 | 22/23 |

For the week ending December 11, Forexite timed the high at **Sunday 7:08 p.m. ET** and low at **Thursday 10:01 p.m. ET** (minute-bar starts). Both fall within the respective H1 windows reported by FXOpen. Prices vary between venues and no raw quote values leave private storage. The primary FXOpen whole-week checks are separate from this comparison.

From this worktree, replay using the captured ZIPs and manifests in the ignored research directory:

```powershell
python -B tools/check_wei_forexite_crosscheck.py `
  --forexite-manifest .secrets/wei-002/forexite-samples/acquisition-manifest.json `
  --fxopen-manifest .secrets/wei-002/fxopen/fxopen-marginal-xagusd-bid-capture-20251201-20261212.json `
  --output .secrets/wei-002/forexite-fxopen-replay.private.json
```

The command refuses to overwrite existing evidence or write a report outside `.secrets/wei-002`. Only summary agreement and coverage counts go to the console. The underlying prices and weekly evidence remain private and are not committed.

Capture SHA-256s: Forexite manifest `5f940f7cc72c4aedee1670648e12bb9a49b4732bcc3a177c662e35c8e47865d0`; FXOpen manifest `a2efecc77224e651e4601316386c612245c4ba8327cf788a7b3f6d1e5884d224`. The full offline replay reproduced all pairs and totals; six focused tests cover UTC/ET and DST, rollover, tampering, and comparison semantics.
