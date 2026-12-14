# WEI-005 production operation and rollback

The production dashboard was merged in [PR #14](https://github.com/davontar-jpg/Harmonexus-Briefing-Engine/pull/14), with exact source and PR checks. [Silver](https://harmonexus-briefing-engine-ve6g9fnnnzsqsubtbwc5yt.streamlit.app/?view=instrument&instrument=XAGUSD) uses the 52 completed weeks ending December 11, 2026. The independent 280-week archive ends October 3, 2025 and is separately labeled. Only aggregate counts, dated watch windows, and release provenance are in the public source. Native prices and private archives are excluded.

The owner-authorized Apps Script HEAD cutover `b3d680f186f5183a385ccf42b35ef5794b11bc81` verified the existing bound workbook, backed up the exact prior server files, and synchronized only the Executive Briefing V2 formatter and five WEI modules. The release JSON has byte parity with the dated provider-reviewed projection. The existing morning scheduler, Telegram/email destinations, Apps Script manifest and deployment configuration, research/market adapters, and scoring were not changed. There is one registered owner-bound Watch trigger at five-minute cadence. No manual notification was sent.

The first eligible Silver watch is December 18 at 09:00 ET (exclusive latest attempt 09:15), ahead of 10:00–11:00 ET. High and low share the 15:00 ET target for their 16:00–17:00 ET windows. Dashboard times are **default targets**, not private settings or delivery receipts. A status scan or accepted provider response is not proof of a Telegram device receipt. Watch context is historical; live inputs that are stale or do not align remain withheld.

## Ongoing renewal

`Harmonexus-WEI-Silver-Refresh` is an owner-session workstation task: Saturday 09:00 ET, a login catch-up, single instance, no password, no cloud deployment permissions. It verified no newly closed week on December 14. The next run can qualify the December 18 close if the owner workstation is available. See [the incremental research runbook](WEI_005_SILVER_REFRESH.md).

The task automatically collects and verifies newly settled **ordinary** weeks and writes a private, price-free publication candidate. It does not auto-promote to GitHub or Apps Script. Review and promote the new aggregate, regenerate the shared schedule and both Apps Script projections from it, and verify parity before the next eligible watch. No Christmas-week FXOpen schedule was qualified at this release. The December 11 schedule lease expires December 19 at 00:00 ET: the website withholds unreviewed dates, and the Watch trigger then skips delivery. Unknown provider closures must not be filled with a cash exchange calendar or a different venue's hours.

## Reversal

1. To stop only the new alerts, run `disableWeeklyExtremeWatch()` as the authenticated owner and verify `inspectWeeklyExtremeWatch()` reports disabled and zero managed watch triggers. Do not run the general trigger installer or remove `sendDailyBriefing`.
2. To revert the Apps Script source, use the scoped `release-weekly-extreme-watch.mjs` rollback from the isolated Apps Script checkout after verifying disabled state. It requires the private, hash-checked original source backup and rejects unrecognized source drift. Never use an unconditional force push to restore.
3. To remove the dashboard publication, revert the WEI follow-up and then PR #14 using the ordinary GitHub review workflow. For an immediate read-only view, append `?terminal=legacy` to the Streamlit base URL without changing its deployment configuration.
4. To pause research acquisition separately, disable the workstation task; preserve the private ledger and immutable capture manifests so later runs can recover legitimately closed weeks.
