# Harmonexus V6 — Character 02: institutional application shell

Character 02 is an opt-in Streamlit terminal built on the Character 01 intelligence contract. The production entry point remains `app.py`. No deployment, workbook write, market refresh, scoring change, or notification was performed.

## Run the review build

```shell
python -m streamlit run v6_terminal.py --server.address 127.0.0.1 --server.fileWatcherType none -- --fixture
```

Use `?view=instrument&instrument=XAGUSD` for the Silver briefing, or paste a stable symbol such as `GOLD` in place of `XAGUSD`. Preview scenarios `--fixture=stale`, `--fixture=failure`, and `--fixture=empty` test unavailable paths. The fixtures are synthetic, visibly labeled, and only load by explicit command-line request.

Without the fixture flag, the terminal reads already-published evidence with the existing batched Sheets reader and a five-minute cache. It uses the established server-side `GOOGLE_SHEET_ID` and `[gcp_service_account]` settings and exposes no configuration values or raw SDK errors. There is no upload control, provider acquisition, secret provisioning or demo fallback. Showing live data awaits a separate authorized, configured release; local visual acceptance used no production reads or credentials.

## Interface and behavior

- **Shell:** a collapsible terminal directory, persistent workspace selection, search by symbol or name, a published-at timestamp and plain-language source health. Search typing reruns only the search section; choosing a result updates the full briefing, URL, and recent list.
- **Navigation:** Global Command Center, Opportunity Radar, Instrument Intelligence, Comparative Intelligence, Intelligence Archive, and Research & Data Observatory. Silver is always pinned. The 19 instruments are grouped by asset class, with directional conviction where available. Favorites and recents persist for the Streamlit session; URLs preserve workspace and instrument, not private preferences.
- **Instrument briefing:** price/basis and observation time, modeled direction, signed calibrated conviction and confidence, regime, assessment, material changes, principal drivers and contradictions, daily-range context and expandable coverage/provenance. The archive charts published score history only, not imputed prices. The Radar surfaces evidence without generating new trade directions or rankings.
- **Visual system:** centralized palette and numeric/typographic roles in `hbe_v6/terminal_visual.py` and `hbe_v6/terminal.css`. It uses visible keyboard focus, legible status labels without color dependence, styling for reduced motion and forced colors, and internal horizontal scrolling for dense tables. It uses system fonts and no new frontend framework or external assets.

## Acceptance evidence

Captured the running terminal in a browser, with fixture data, at these exact pixel sizes:

| Capture | Result |
| --- | --- |
| `silver-1920x1080.jpg` | Full directory and briefing, no horizontal page overflow. |
| `silver-1440x900.jpg` | Active workspace, masthead, and four aligned readings fit. |
| `silver-1366x768.jpg` | Desktop layout remains legible without clipping; briefing scrolls vertically. |
| `silver-390x844.jpg` | Compact Directory control, single-column briefing, and two-by-two metric strip. No page overflow. |

Screenshots are retained under the local `review-v6-character-02` directory outside the repository. An extra 768×1024 browser check passed. In the 390px Global Command Center, the 672px table scrolled inside a 348px region; the page itself did not scroll horizontally. The final browser pass reached all six named headings with no app exceptions. Keyboard search switched Silver → Gold → Silver and updated the URL. Visible focus was confirmed on an analytical table region. The browser audit corrected a fragment routing bug, ambiguous metric-label spacing, a missing textual mobile Directory label, and cramped multi-column tables.

Validation: 146 Python tests and six subtests, 43 JavaScript tests, Apps Script syntax and build checks. Python coverage includes all 19 identity renders, route and preference transitions, chart input and evidence safeguards, mock workbook source, and stale/failure/missing-credentials scenarios. Browser verification did not exercise a configured production workbook, measure live Sheets latency, or confirm a screen reader outside the browser's accessibility tree.

## Preservation and rollback

This commit is additive. The legacy dashboard, Apps Script, production workbook access/configuration, credentials, scoring, triggers, and Telegram/email delivery are unchanged. Stop the local V6 preview and run `app.py` to return to V5 immediately. No production rollback is needed because this phase was not published.
