# Harmonexus V6 — Character 03: instrument intelligence workspaces

The V6 Instrument Intelligence route opens six analytical views for each of the 19 registered instruments. Executive is the default and brings together the existing score, evidence, material change, valid thesis conditions and near-term catalysts. The detailed views load on selection; the terminal retains each instrument's last selected view for the session. An open, non-fixture instrument view refreshes on the existing five-minute read-cache cadence; this is a browser-session refresh, not an engine trigger or provider refresh. Production still uses `app.py`.

## Evidence boundaries

| View | Authority and handling |
| --- | --- |
| Executive | Existing `Instrument_Scores` and qualified published executive/Structure evidence. Leading and secondary drivers follow the published order. Contradictions, changes, and conditional confirmation/invalidation remain separate. An old or unattributed Structure row does not become a current thesis. |
| Price & Auction | HEL-035 closed-bar midpoint and range observations, sessions and qualified structural references. Current gauges require aligned fresh evidence. An interactive chart renders only an authorized OHLC series with supported resolutions; it never derives candles from model scores, reference yields, or aggregated range data. No OHLC-derived order-book claims. |
| Macro & Fundamentals | Instrument-specific research relationships are labeled as context; published FRED reference yields and exact CFTC futures proxies are separately dated and labeled. DXY directional bias is not an index level or executable price. |
| Intermarket | Actual registered peers, model direction, freshness and published historical pair findings when qualified. Model alignment, historical correlation and observed confirmation are distinct; HEL-034 shadow evidence does not feed scoring. |
| Historical Research | Existing Silver timing, range, session/event-regime and retracement aggregates. Other cohorts come from their own registered research aliases and remain separate. Daily-only data does not imply hourly or session findings. Historical frequencies are not forward probabilities. |
| Trend Preservation & Risk | Approved Silver trail values: Daily 177 bullish / 166 bearish; Weekly 595 bullish / 601 bearish, with visual priority; Monthly pending. Supporting Research & Validation is collapsed by default. Point conversion is assumed, broker verification is unavailable, and the reference is neither a current-volatility adjustment nor an operational stop. Other instruments do not inherit the Silver trail. |

The official calendar is read from the existing HEL-035 operational packet and filtered by instrument and transmission channel. Historical and tentative records are not promoted to verified current catalysts. Chart markers are limited to verified scheduled events within the eligible time window and chart support.

## Chart data availability

Read-only schema checks found `Instrument_Scores`, `FRED_Raw`, `CFTC_Raw`, `Relationship_Cache`, `Structure`, and `HEL_035_Runtime`. The inspected HEL-035 packet published Silver's qualified biquote midpoint and range data, not the underlying candle series. The sampled legacy Structure header did not include the source/quality fields required for operational authority. Stale and unqualified evidence remains visibly withheld.

The normal V6 dashboard does not access the private Apps Script candle buffers or infer OHLC. An already authorized local HistData SQLite archive can be read in **loopback-only mode**, only when the operator explicitly supplies the archive path. It is read-only and historical; it supports completed M5, M15, H1 and H4 intervals. D/W/monthly candles and raw live candles have not qualified here. No private candles were exported, committed, or used in the screenshots.

```shell
python -m streamlit run v6_terminal.py --server.address 127.0.0.1 --server.fileWatcherType none -- --fixture
```

For a private historical review, use the [unlocked local CIO launch](V6_CHARACTER_07_CIO_ARCHIVE.md), remove `--fixture`, and also supply `--private-silver-history=PATH` after the Streamlit argument separator, only with an already authorized SQLite path. A loopback bind and an unlocked owner session are both required. This does not add or activate a production data feed.

## Verification and rollback

- Browser acceptance used the explicitly synthetic local fixture. All six Silver tabs opened consecutively. M5/M15 resolution switched in the actual Plotly chart. At 390px, tabs scrolled within the rail without page overflow, and Supporting Research & Validation was initially collapsed. Switching to USDJPY produced its own Executive view without a Silver trail; reopening Silver restored its last selected view.
- This audit fixed a tab widget identity reset that dropped alternate clicks. No chart is synthesized in explicit stale, failed, or empty fixture states.
- Desktop chart and mobile trail screenshots are saved in the local `review-v6-character-03` directory outside the repository. The V6 terminal was not published, and no private live browser session was exercised.
- Tested on Streamlit 1.59.2 with stateful tabs. The five-minute browser refresh interval was tested deterministically; no configured live session was left running to exercise it.
- Final regression: 182 Python tests and six subtests, 43 JavaScript tests, Python compilation, and repository Apps Script syntax/build passed.
- Character 03 does not change production scoring, acquisition, the workbook, delivery, or the production dashboard entry. Disable the local V6 preview or revert the Character 03 commit to return to Character 02; no production rollback is needed.
