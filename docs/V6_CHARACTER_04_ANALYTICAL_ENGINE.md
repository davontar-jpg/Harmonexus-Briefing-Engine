# Harmonexus V6 — Character 04: universal analytical intelligence

Character 04 adds reusable, research-only methods and a 19-instrument × 17-capability inventory. The opt-in V6 terminal exposes it under **Research & Data Observatory → Universal analytical capability matrix**. Individual instruments expose their profile under **Historical Research**, and their relationship definitions under **Intermarket**. The existing Executive view remains the interpretation of the published instrument packet. No research result is allowed to set its direction, confidence, or score.

## What is populated

- All 19 registered instruments have instrument-specific fundamental and peer definitions, independently assessed capabilities, and a matching published historical cohort as of December 11, 2026. Archive findings remain scoped to their provider alias and sample. Overlapping providers are not pooled, and daily-only sources do not establish intraday support.
- Silver retains its pinned daily and weekly historical trail, exact point figures, archive extreme timing and event/session observations. Monthly trend, verified broker points, current volatility adjustment, and operational trailing are still withheld. Available closed-bar validation applies to the observation, not to trade execution.
- Existing dated reference yields, CFTC proxies, and published relationship evidence are displayed when the canonical snapshot qualifies them. The new methods do not turn FRED valuation dates, model score histories, or aggregates into synchronized OHLC or relative-return series.
- Silver's three published analog evaluations are retained in the instrument capability profile. None was promoted, including the smaller HistData cohort whose median analog error exceeded its baseline. New analog and volatility results have explicit rejected or insufficient states, not a zero or a silent fallback.

The rollout preference is Silver, Gold and Platinum, the registered currency majors/crosses, equity indices, Copper, then the remaining registered instruments. An eligible study can be used without waiting for a different instrument. There is no new live price connection, license grant, or inferred holiday calendar.

## Research interfaces

| Module | Inputs and release boundary |
| --- | --- |
| `hbe_v6/analytics_temporal.py` | `analyze_temporal` takes authorized homogeneous OHLC, timestamps denoting actual availability, an explicit instrument calendar covering every open and closed date, venue timezone, a specified week start, and ordered session intervals. It classifies complete daily, weekly, and monthly periods; times peaks and troughs; reports added/cumulative session ranges and prior-only range baselines; and conditions only on pre-open-known event records. Intrabar event ordering stays unknown when bars cannot resolve it. |
| `hbe_v6/analytics_trend.py` | `build_trend_sample`, `measure_path`, `replay` and `assess_volatility` cover both directions and the five holding horizons. They separate retrospective paths from entry-known replay, preserve quote units, use explicit costs and conservative fills, purge overlapping/crossing samples, and compare a predeclared point-in-time volatility regime policy to a fixed baseline with an untouched chronological holdout. Long-term, recent, current, and qualified research values are distinct; none creates an operational stop. |
| `hbe_v6/analytics_relationships.py` | `relationship_definitions` and `evaluate_relationships` distinguish economic context, empirical research, shadow, and validated factor authority. Analyses use exactly matched UTC observation intervals and actual publication times. Price series use log returns; percent yields use changes in basis points. Compare rolling relationships, agreement/divergence, relative change, predeclared lags, stability and known-at regime tags. Multiple tests are adjusted across the nominated family; the circular-shift diagnostic is not causal proof. |
| `hbe_v6/analytics_analogs.py` | `qualify_analog_study` compares one frozen nearest-neighbor method with the unconditional fit median on paired, non-overlapping evaluation outcomes. Match one instrument, horizon, unit and source scope. Every required feature must already be available at its decision time; missing values are not imputed. Exclude unpublished outcomes and respect the evaluation cutoff. Very weak support and inadequate baseline improvement withhold the description. `describe_analogs` returns historical outcomes only, never a forecast. |
| `hbe_v6/analytics_evidence.py` | `attach_research_evidence` can fill empty canonical range, extreme-timing, or analog facets with explicitly authorized descriptive research. It checks identity, known units, and availability at the snapshot. It does not replace observed/stale evidence, alter production fields, or attach synthetic research to live output. |

Operational, replay and descriptive use are separate. An operator must verify licensing, provenance, timezone/session rules, exact price units and costs before a new study. Declare thresholds, pair families and holds before the evaluation window. Record the study plan and rejection, reserve a new untouched cohort for tuning changes, and do not count a repeated run against the same periods as independent validation. The code does not acquire private series, infer session holidays, or promote factors into scoring.

## Opt-in review and rollback

```shell
python -m streamlit run v6_terminal.py --server.address 127.0.0.1 --server.fileWatcherType none -- --fixture
```

The fixture exercises the Observatory and workspace disclosure without a live connection. The actual historical inventory was checked separately from the fixture against the existing versioned archive. For any new time-series study, supply a licensed known-at series and explicit instrument calendar externally. Do not enable private data in a shared deployment.

Validation passed: 223 Python tests and six subtests, 43 JavaScript tests, Python compilation, and Apps Script syntax/build. Browser review confirmed the 19 instrument rows and 17 capabilities, Gold and Silver evidence isolation, the relationship catalog, all three retained Silver analog results, and contained horizontal scrolling at 390px. The review screenshot is stored outside the repository in `review-v6-character-04`; it is a local fixture capture, not a live deployment.

The production dashboard still starts at `app.py`. No Apps Script code, workbook, data acquisition, research artifact, scoring, notifications, or production settings changed. The feature remains a local V6 commit. Revert the Character 04 commit or stop the local preview to return to Character 03; production needs no rollback.
