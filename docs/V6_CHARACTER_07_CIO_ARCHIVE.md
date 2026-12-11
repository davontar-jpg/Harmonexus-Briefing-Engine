# V6 Character 07: Intelligence Archive and Personal CIO Workspace

## Evidence and authority

The public terminal searches the authorized `Score_History` archive using its exact UTC-normalized worksheet timestamps. It is searchable by scope, publication dates, instrument, asset class, direction, regime, archived calibrated conviction, material change, contemporaneous event attachment when present, and snapshot identity. A signed model reading is not a historical return or trade. Originals, later explicitly linked corrections, retrospective work, and reconstructions have separate record types. The current workbook contributes originals only: absence of a correction, event, condition, or historical period is not filled from current data. Conflicting copies are quarantined. Continuity breaks on missing intervals or published prior-field mismatches; the timeline reports evidence differences without attributing market causation.

| Existing input checked | How V6 uses it |
|---|---|
| Workbook `Score_History` | Verified actual publications and material flags. The scope of a point is the declared publication timestamp, not the time before which a later edit could never have occurred. |
| `Instrument_Scores`, current HEL-035 runtime | Current terminal and shared Executive Briefing V2 context only. No historical backfill is inferred from the latest runtime. |
| Workbook `Briefing`, `Notification_Log` | The former is a legacy layout; the latter is an operational delivery ledger. Neither is proof of a historical V2 edition or used as public content. |
| Telegram and Gmail | Existing application source freezes daily editions in protected Script Properties. The frozen store and Telegram chat history are not imported. A bounded Gmail search found at least 10 Harmonexus daily messages in the connected mailbox, without retrieving bodies or destinations; it does not prove every delivery or provide a public archive. |
| Silver historical research | Remains available on its published workspace and through the observatory. These dated research artifacts are not rewritten as original market theses; only approved bookmarks can be saved. |

The original source does not archive the exact CIO narrative, historical cross-desk confirmation/invalidation, or the full event catalogue alongside every score. The interface labels these as unavailable unless evidence was explicitly time-bound. No historical briefing is fabricated or imported from private correspondence.

## Private CIO launch

```powershell
$env:HBE_CIO_PASSWORD = Read-Host 'Choose a private local CIO passphrase of 16 or more characters' -MaskInput
python -m streamlit run v6_terminal.py --server.address 127.0.0.1 -- --private-cio
Remove-Item Env:HBE_CIO_PASSWORD
```

Open the URL on the same machine, using literal loopback. In **Personal CIO Workspace**, unlock the session. The password is supplied locally, never stored in SQLite, and not displayed in reports. Do not use a reverse proxy, port forwarding, or the hosted app for this owner feature. A missing password, fixture run, non-loopback bind, invalid request, or locked session does not open private storage. Local owner sessions have a bounded lease and a lock action. Standard shared-mode favorites and temporary priorities remain session-only.

The unlocked workspace keeps Silver permanent and can persist favorites, temporary priorities, recents, research bookmarks, notes, and selected validated derived snapshots. Upcoming catalysts use the current verified published source. Use **Retain current workbook history locally** for an explicit capture of qualified originals beyond the workbook window. It adds no schedule and never writes back to the workbook. Manual position context is session-only, analytical and isolated from scoring and downloads. Do not enter brokerage credentials.

## Retention and exports

- The derived local archive and personal data occupy separate Git-ignored databases. The archive keeps up to 25,000 original/conflict identities for 730 days. Same records deduplicate; discovered disagreements do not overwrite old payloads. Reads prior to discovery remain as known then. No provider bars, login credentials, raw workbook cell payloads, or mail are ingested. Protect the storage with local filesystem permissions and approved backups; do not put it on a shared host.
- Owner favorites are bounded (25), temporary priorities expire after 7 days, recents are capped at 5 for 45 days, notes at 80 for 365 days, research bookmarks at 20 for 730 days, and saved snapshots at 120 for 730 days. An eight-hour session lease does not make any position persistent.
- Instrument, reference, global and comparison views export branded Markdown derived from their canonical readings. Historical exports preserve the original, known and correction clocks and safe source identity. Download generation has no delivery or mutation path. Raw history, private notes, owner preferences, positions, private paths, notification logs and recipients are excluded.

**Evidence:** A bounded read sampled 47 actual score rows across 19 instruments from November 30 to December 11, 2026. A temporary local archive retained and reloaded all 47, a second capture added none, two retained transitions carried changed fields, and the selected historical Markdown matched its saved identity. The test database was disposable; normal owner capture requires the local authenticated workspace. This does not assert that every interim timestamp or historical edition is retained.
