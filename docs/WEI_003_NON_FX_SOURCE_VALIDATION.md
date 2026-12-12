# WEI-003 non-FX source validation

Cutoff: December 11, 2026 close (Eastern). These are private descriptive research cohorts, not alerts, predictive probabilities, or substitutions for a benchmark. The application can identify a comparison cohort separately from the registered instrument.

## Reconciled index-CFD coverage

The [FXOpen quote API](https://api-hub.fxopen.com/swagger/index.html) exposes independent H1, D1 and W1 quote responses. The [contract specifications](https://support.fxopen.com/portal/en/kb/articles/contract-specifications) identify the three contracts below as CFDs. FXOpen Marginal Bid only; no splice with cash, futures, or other providers. Dated FXOpen publications govern holiday exceptions; for example, the [Good Friday notice](https://fxopen.com/en/news/easter-2026-changes-to-trading-hours/) distinguishes the shortened index-CFD session from the closed Silver market, and [Thanksgiving](https://fxopen.com/en/news/trading-hours-schedule-for-us-thanksgiving/) distinguishes the Thursday and Friday cutoffs.

| Registry workspace | Separately named quote | Native H1 / D1 / W1 observations | Qualified weeks | Withheld |
| --- | --- | ---: | ---: | --- |
| US30 | `#WS30m`, Wall Street 30 bid CFD | 5,892 / 312 / 52 | 51/52 | Week ended March 13: unexplained missing H1 bar. |
| SPX500 | `#SPXm`, S&P 500 bid CFD | 5,894 / 312 / 52 | 51/52 | Week ended February 20: a quote bucket after the published Presidents' Day cutoff. |
| NAS100 | `#NDXm`, Nasdaq-100 bid CFD | 5,893 / 312 / 52 | 52/52 | None. |

The 52 elapsed weeks run December 19, 2025 through December 11, 2026. All three have 13/13 and 26/26 qualified for those separate recent horizons. The generator rejects all unknown grid divergences and requires exact OHLC agreement between the complete H1 grid and both native D1 and W1 responses. Holidays with partial final H1 candles are counted at native candle resolution; this does not assign a minute to the extreme. A missing opportunity is not a zero observation. No separate multi-year, fully reconciled index-CFD cohort is claimed.

The CFD cohort's 52-week descriptive summaries are below. Parentheses give weekday occurrence and joint window occurrence with the same denominator. Ties are retained. This is not a ranking or a watch for the registered cash benchmarks.

| Quote context | Weekly high | Weekly low |
| --- | --- | --- |
| Wall Street 30 bid CFD | Thursday 11:00–12:00 ET (14/51; 3/51) | Friday 09:00–10:00 ET (14/51; 5/51) |
| S&P 500 bid CFD | Friday 10:00–11:00 ET (15/51; 3/51) | Friday 15:00–16:00 ET (13/51; 4/51) |
| Nasdaq-100 bid CFD | Wednesday 09:00–10:00 or 13:00–14:00 ET (15/52; each 3/52); Friday 11:00–12:00 ET (15/52; 5/52) | Friday 15:00–16:00 ET (13/52; 4/52) |

### Independent quote timing check

The existing [Forexite public archive](https://www.forexite.com/free_forex_quotes/forex_history_arhiv.html) supplied 311 hash-verified day ZIPs with 360,820 `DJIUSD`, 360,816 `SPXUSD`, and 360,806 `NDQUSD` minute observations. For comparison only, the FXOpen grid was intersected with independent Forexite quote hours. A paired week needed at least 55 unconflicted Forexite minute records in every FXOpen session hour. Matching uses the sets of tied provider extreme hours/dates. This independently checks broad quote timing; it does not prove common market identity, prices, exact minute, a complete independent minute tape, or cash coverage.

| Quote context | Paired weeks | High same hour / same ET date | Low same hour / same ET date |
| --- | ---: | ---: | ---: |
| Wall Street 30 | 45 | 40 / 43 | 44 / 44 |
| S&P 500 | 44 | 43 / 43 | 42 / 43 |
| Nasdaq-100 | 44 | 42 / 43 | 42 / 43 |

## Exact-series acquisition status

| Coverage remaining | Evidence checked | Why no exact timing was promoted |
| --- | --- | --- |
| US30, SPX500, NAS100 cash | Existing cash H1 chart exports; distinct CFD archives; official [Cboe cash-index history](https://www.cboe.com/data/global-indices-feed) and [Nasdaq/CME cash-index products](https://www.cmegroup.com/market-data/browse-data/equity-index-data.html). | Approved machine use/display of the local TradingView exports is not established. Cboe offers licensed data; CFD quotes have materially different session scopes. |
| RUSSELL2000 | Local OANDA and IG H1 chart exports; [Dukascopy CFD catalog](https://www.dukascopy.com/swiss/english/cfd/range-of-markets/?lang=en) and [export documentation](https://wiki.dukascopy.com/en/development/data-export/); licensed Cboe/FTSE Russell. | Broker CFDs and RTY futures are distinct. No cleared, validated source for these registered cash benchmarks. No broker entitlement or subscription inferred. |
| DXY | Existing `TVC_DXY` D1; [ICE exact product](https://developer.ice.com/fixed-income-data-services/catalog/ice-data-indices-currency-indices); public [HistData](https://www.histdata.com/f-a-q/) UDX/USD and 372,757 usable Forexite `USXUSD` quote records; FXOpen announced `#DXY` but the documented public quote endpoint did not expose a usable native history. | No verified ICE-equivalent intraday lineage, session completeness, or publishing grant. No ETF, Fed broad-index, ICE futures, or dealer basket substitution. |
| COPPER, PLATINUM | Local `COMEX_DL_HG1!` / `NYMEX_DL_PL1!` H1 continuous exports; official [CME contract/session data](https://www.cmegroup.com/trading-hours.html); independent Dukascopy market catalog. | A roll-qualified, authorized native intraday futures series was not established. Unspecified contract stitching, miner ETFs, and separate dealer CFDs cannot represent those series. |
| US2Y, US5Y, US10Y, US30Y | Existing TVC H1 yield chart exports, separate from [Federal Reserve H.15](https://www.federalreserve.gov/releases/h15/) recorded scored DGS rates. | U.S. daily modeled constant-maturity observations are not intraday yields. TradingView machine-use lineage/rights unverified; Treasury futures prices are not the yields. |
| DE10Y and USCRUDEFP references | Existing Bundesbank current-issue daily source and EIA nationwide monthly first-purchase survey in the V6 reference catalog. | Neither series has native intraday extrema. Neither futures prices nor timestamps of data publication fill this gap. |

Owner files and all quote snapshots stayed in their existing or ignored local locations. Only the approved derived statistics can cross the private research boundary. No acquisition schedule, score, production data source, or notification setting is changed.

The documented [QuantConnect cash-index data](https://www.quantconnect.com/docs/v2/writing-algorithms/datasets/quantconnect/cash-indices) is a candidate for research **inside its cloud** if an authorized account and instrument lineage are confirmed; [cloud research rights and local download rights differ](https://www.quantconnect.com/docs/v2/cloud-platform/datasets/licensing). No account, local-download rights, or publishing rights were established. The [FirstRate SPX sample](https://firstratedata.com/i/index/SPX) is explicitly a sample; its public archive hostname did not resolve from the workstation, and a working sample would still not supply the requested recent and long cohorts.

## Reproduction

Use `tools/build_wei_nonfx_cohorts.py capture` to collect one documented source at a time, then `build` with one immutable manifest per instrument to generate the shared publication input. Use `tools/check_wei_index_cfd_overlap.py` to verify the independent quote comparison from the existing audited Forexite archive. Each command exposes its flags through `--help`. Artifacts from these commands remain under ignored `.secrets/wei-003/`. Treat a new holiday or source-grid discrepancy as a reason to hold the affected week pending evidence, not permission to synthesize it.
