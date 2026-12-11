"""Read-only Silver archives and the exact approved executive trail projection."""
from collections.abc import Mapping
from datetime import datetime, timezone
from html import escape
from math import isfinite
import os

import streamlit as st

from security_redaction import redact_for_display
from silver_temporal_view_v2 import (
    PUBLIC_ARCHIVE, WEEKDAYS, read_archive_snapshot, read_published_observations,
)
from silver_trend_executive_view import ORDER, load_executive_points, load_trend_reference

from .contracts import InstrumentIntelligence

_SIDES = ("Bullish", "Bearish")
_LABELS = {"daily": "Daily", "weekly": "Weekly", "monthly": "Monthly"}
_ARCHIVES = {
    "longM5": "Full sessions · EV Trading Labs / Dukascopy",
    "longCoreM5": "Core hours · EV Trading Labs / Dukascopy",
    "histCoreM5": "Recent core hours · HistData",
}
_TRAIL_STYLE = """
<style>
.hx-trail-strip {
  display:grid; grid-template-columns: minmax(0,1fr) minmax(0,1.3fr) minmax(0,1fr);
  align-items:stretch; gap:var(--hbe-space-3); margin:var(--hbe-space-4) 0;
}
.hx-trail-band {
  min-width:0; padding:var(--hbe-space-4); background:var(--hbe-graphite);
  border-top:2px solid var(--hbe-rule); box-sizing:border-box;
}
.hx-trail-primary {border-top-color:var(--hbe-identity); background:var(--hbe-surface);}
.hx-trail-band h3 {font-size:1rem; margin:0 0 var(--hbe-space-2);}
.hx-trail-values {
  display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--hbe-space-3);
  margin:var(--hbe-space-3) 0 0;
}
.hx-trail-values dt {font-size:.77rem;color:var(--hbe-muted);}
.hx-trail-values dd {margin:0;font-variant-numeric:tabular-nums;font-size:1.05rem;}
.hx-trail-values dd strong {font-size:clamp(1.4rem,3.4vw,2.1rem);color:var(--hbe-text);}
.hx-trail-primary .hx-trail-values dd strong {font-size:clamp(1.7rem,4vw,2.6rem);}
@media(max-width:720px){.hx-trail-strip{grid-template-columns:minmax(0,1fr);} }
</style>
"""


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _timestamp(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _decimal(value):
    return f"{value:,.3f}".rstrip("0").rstrip(".") if _finite(value) else "—"


def _count(value):
    return f"{value:,}" if type(value) is int and value >= 0 else "—"


def _probability(value):
    return f"{value:.1%}" if _finite(value) and 0 <= value <= 1 else "—"


def _shown(value):
    return escape(str(value)[:220]) if value is not None else "—"


def _table(title, columns, rows):
    rows = list(rows)[:150]
    if not rows:
        st.caption(f"{title}: no qualifying observations in this archive slice.")
        return
    content = "".join(
        "<tr>" + "".join(f"<td>{_shown(value)}</td>" for value in row) + "</tr>"
        for row in rows
    )
    st.html(
        f'<div class="hbe-table-scroll" role="region" aria-label="{_shown(title)}" tabindex="0">'
        f'<table class="hbe-table"><caption>{_shown(title)}</caption><thead><tr>'
        + "".join(f'<th scope="col">{_shown(col)}</th>' for col in columns)
        + f"</tr></thead><tbody>{content}</tbody></table></div>"
    )


def _silver(item: InstrumentIntelligence) -> bool:
    return item.instrument["id"] == "XAGUSD"


def _approved_trails(item: InstrumentIntelligence):
    if not _silver(item):
        return None
    try:
        report = load_trend_reference()
        end = _timestamp(report["long"]["last"])
        if end is None or end > item.generated_at:
            return None
        points = load_executive_points()
        executive = points["executive"]
        rows = executive["rows"]
        if [row["key"] for row in rows] != list(_LABELS):
            return None
        for row in rows:
            if set(row["points"]) != set(_SIDES):
                return None
            for point in row["points"].values():
                if row["key"] == "monthly" and point is not None:
                    # Monthly and live-volatility evidence were not promoted in this release.
                    return None
                if point is not None and (type(point) is not int or point <= 0):
                    return None
        return report, points
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def silver_overview(item: InstrumentIntelligence) -> tuple[str, ...]:
    """One historical (not current) sentence for the Executive workspace."""
    approved = _approved_trails(item)
    if approved is None:
        return ()
    rows = approved[1]["executive"]["rows"]
    weekly = next(row["points"] for row in rows if row["key"] == "weekly")
    if any(weekly[side] is None for side in _SIDES):
        return ()
    return (
        f"Silver historical weekly trail: bullish {weekly['Bullish']} pts / bearish "
        f"{weekly['Bearish']} pts. Assumed broker-point conversion; not a validated stop.",
    )


def _trail_html(executive) -> str:
    bands = []
    for row in executive["rows"]:
        key, points = row["key"], row["points"]
        priority = '<p class="hbe-eyebrow">Primary holding reference</p>' if key == "weekly" else ""
        values = "".join(
            f"<div><dt>{side}</dt><dd><strong>{points[side]}</strong> pts</dd></div>"
            if points[side] is not None else f"<div><dt>{side}</dt><dd>Pending</dd></div>"
            for side in _SIDES
        )
        body = (f'<dl class="hx-trail-values">{values}</dl>' if any(v is not None for v in points.values())
                else f'<p class="hbe-context">{_shown(executive["pending"])}</p>')
        accent = " hx-trail-primary" if key == "weekly" else ""
        bands.append(f'<section class="hx-trail-band{accent}">{priority}<h3>{_LABELS[key]} trend trail</h3>'
                     f"{body}</section>")
    return _TRAIL_STYLE + '<div class="hx-trail-strip">' + "".join(bands) + "</div>"


def _hit_rate(row):
    n = _mapping(row).get("n")
    hits = _mapping(row).get("hits")
    return f"{_count(hits)}/{_count(n)} · {_probability(row.get('rate'))}" if n else "—"


def _trend_details(report, projection):
    horizon_groups = report["long"]["horizons"]
    _table("Historical continuation anatomy · USD/oz",
           ("Horizon", "Direction", "Recovered n", "Median", "75th", "90th", "P75 year-block interval"),
           (
               (
                   h["label"], side, _count(d["n"]), *[_decimal(d.get(q)) for q in ("p50", "p75", "p90")],
                   " – ".join(map(_decimal, r["retrospective"].get("p75YearBlock95") or ())) or "—",
               )
               for h in horizon_groups.values()
               for side, r in h["directions"].items()
               if (d := r["retrospective"]["recovered"])
           ))
    st.caption("EV Trading Labs / Dukascopy archived M5 bid. USD/oz results are descriptive. "
               "Year-block intervals describe archive sensitivity, not live probability.")
    horizon = st.selectbox("Holding horizon", ORDER, format_func=lambda key: horizon_groups[key]["label"],
                           index=0, key="workspace_silver_horizon")
    side = st.selectbox("Continuation direction", _SIDES, key="workspace_silver_side")
    r = horizon_groups[horizon]["directions"][side]
    d = r["discrimination"]
    st.caption(f"Observable-prefix cohorts: {_count(d['healthyN'])} healthy · "
               f"{_count(d['deterioratingN'])} failed or reversed · "
               f"drawdown separation AUC {_decimal(d['largerDrawdownAUC'])} (not a live signal).")
    _table("Observable-prefix comparison · USD/oz", ("Outcome", "Samples", "Median", "75th", "90th"),
           ((state.title(), _count(v["n"]), *[_decimal(v.get(q)) for q in ("p50", "p75", "p90")])
            for state, v in r["outcomesDrawdown"].items()))
    _table("Retracement and excursion", ("Metric", "Samples", "Median", "75th", "90th"),
           ((label, _count(v["n"]), *[_decimal(v.get(q)) for q in ("p50", "p75", "p90")])
            for label, v in (
                ("Recovered / lagged daily range", r["retrospective"]["normalized"]),
                ("Recovered / price expansion", r["retrospective"]["fractionOfExpansion"]),
                ("Pullback duration (minutes)", r["retrospective"]["pullbackMinutes"]),
                ("Recovery after trough (minutes)", r["retrospective"]["recoveryMinutes"]),
                ("Favorable excursion (USD/oz)", r["mfe"]), ("Adverse excursion (USD/oz)", r["mae"]),
            )))
    replays = {"2024–25 reviewed replay": "previouslyExaminedReplay", "2023 validation": "validation"}
    split = st.selectbox("Chronological evaluation", tuple(replays), key="workspace_silver_replay")
    _table("Hypothetical width and activation comparison",
           ("Width", "Activation", "Cost / lagged day range", "n", "Healthy survival", "Deterioration exit",
            "Consolidation exit", "Net retained median", "Giveback median"),
           (
               (c["policy"], c["activation"], _probability(c["costFraction"]), _count(c["n"]),
                _hit_rate(c["survival"]), _hit_rate(c["deteriorationExit"]), _hit_rate(c["consolidationExit"]),
                _decimal(c["retained"].get("p50")), _decimal(c["giveback"].get("p50")))
               for c in r["replay"][replays[split]] if c["n"]
           ))
    _table("Five-session entry-time sensitivity · distinct overlapping cohorts",
           ("Entry clock", "Direction", "Healthy", "Recovered n", "Median (USD/oz)"),
           ((clock, s, _count(v["outcomes"].get("healthy")), _count(v["recovered"]["n"]),
             _decimal(v["recovered"].get("p50")))
            for clock, groups in report["long"]["timing"].items() for s, v in groups.items() if s == side))
    for line in report["briefing"]["email"][-3:]:
        st.caption(escape(line).replace("$", r"\$"))
    checks = projection["checks"]
    _table("Monthly sensitivity · 20 weekdays; separate samples",
           ("Archive", "Nonoverlapping windows", "Recovered bullish", "Recovered bearish"),
           ((label, _count(checks[key]["nonoverlappingWindows"]),
             *[_count(checks[key]["directions"][s]["recovered"]["n"]) for s in _SIDES])
            for key, label in (("archiveFullMonthly", "EV full session"), ("archiveCoreMonthly", "EV core hours"),
                               ("recentCoreMonthly", "HistData core hours"))))
    _table("Weekly volatility normalization · no operational reference",
           ("Direction", "Archive fit", "Later archive", "Recent HistData", "Fit P75 available"),
           ((name, _count(check["fitN"]), _count(check["archiveCheckN"]), _count(check["recentCheckN"]),
             "Yes" if check["fitP75"] is not None else "No")
            for name, check in checks["weeklyNormalized"].items()))


def render_trend(item: InstrumentIntelligence) -> None:
    if not _silver(item):
        st.info("No qualified trend-preservation study is registered for this instrument.")
        return
    approved = _approved_trails(item)
    if approved is None:
        st.info("The published Silver trend study is unavailable or does not match this snapshot.")
        return
    report, projection = approved
    executive = projection["executive"]
    st.html("<h2>Trend-preservation references</h2>" + _trail_html(executive)
            + f'<p><strong>Interpretation:</strong> {_shown(executive["interpretation"])}</p>'
              f'<p class="hbe-context">{_shown(executive["qualification"])}</p>')
    details = st.expander("Supporting Research & Validation", expanded=False,
                          key="workspace_silver_trend_support", on_change="rerun")
    if details.open:
        with details:
            try:
                _trend_details(report, projection)
            except (KeyError, ValueError, TypeError, AttributeError):
                st.info("Some archived validation details are not available for this release.")


def _archives_for(item):
    """Retain provider separation; an archive cannot include observations after the snapshot."""
    if not _silver(item):
        return None, {}
    try:
        report = read_published_observations(PUBLIC_ARCHIVE, PUBLIC_ARCHIVE.stat().st_mtime_ns)
        sections = {}
        for key in _ARCHIVES:
            archive = report["sections"][key]
            start = _timestamp(archive["first"])
            end = _timestamp(archive["sourceAsOf"])
            if start is not None and end is not None and start <= end <= item.generated_at:
                sections[key] = archive
        return report, sections
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None, {}


def silver_research_coverage(item: InstrumentIntelligence) -> frozenset[str]:
    """Capability inputs from existing validated aggregates; never read raw bars."""
    if not _silver(item):
        return frozenset()
    coverage = set()
    if _approved_trails(item) is not None:
        coverage.add("trend_preservation")
    _, archives = _archives_for(item)
    for record in archives.values():
        if record.get("daily"):
            coverage.update(("daily", "extreme_timing"))
        if record.get("weeklyExtremes"):
            coverage.update(("weekly", "extreme_timing"))
        if record.get("daily") and record.get("sessionScope"):
            coverage.add("session_behavior")
        if any(isinstance(event, Mapping) and event for event in _mapping(record.get("events")).values()):
            coverage.add("event_conditioning")
        if _mapping(record.get("analogCandidate")).get("promoted") is False:
            coverage.add("analog_rejected")
    return frozenset(coverage)


def silver_analog_validation(item: InstrumentIntelligence) -> tuple[tuple[str, int, float, float], ...]:
    """Keep failed or inconclusive published comparisons discoverable."""
    _, archives = _archives_for(item)
    results = []
    for name, record in archives.items():
        result = _mapping(record.get("analogCandidate"))
        n = result.get("pairedHoldoutN")
        analog = _mapping(result.get("analogAbsoluteError")).get("p50")
        baseline = _mapping(result.get("baselineAbsoluteError")).get("p50")
        if result.get("promoted") is False and type(n) is int and n > 0 and _finite(analog) and _finite(baseline):
            results.append((_ARCHIVES[name], n, analog, baseline))
    return tuple(results)


def _timing_leader(rows):
    candidates = [(name, record["hits"]) for name, record in _mapping(rows).items()
                  if _mapping(record).get("n", 0) > 0 and type(_mapping(record).get("hits")) is int]
    if not candidates:
        return None
    most = max(value for _, value in candidates)
    return ", ".join(name for name, value in candidates if value == most)


def _timing_overview(archive):
    weekly = _mapping(_mapping(archive.get("weeklyExtremes")).get("full"))
    daily = _mapping(_mapping(_mapping(archive.get("daily")).get("full")).get("extremes"))
    outcome = []
    for name, groups in (("Daily high", _mapping(daily.get("high")).get("marketWindows")),
                         ("Daily low", _mapping(daily.get("low")).get("marketWindows")),
                         ("Weekly high", weekly.get("high")), ("Weekly low", weekly.get("low"))):
        best = _timing_leader(groups)
        if best:
            outcome.append((name, best))
    return tuple(outcome)


def _weekly_archive(windows):
    for side in ("high", "low"):
        if side in windows.get("full", {}):
            yield (side.title(), "Full archive", *(windows["full"][side].get(day) for day in WEEKDAYS))
        for span, values in windows.get("rollingCalendarWeeks", {}).get(side, {}).items():
            yield (side.title(), f"{span} calendar weeks", *(values.get(day) for day in WEEKDAYS))


def _frequency(value):
    value = _mapping(value)
    return f"{_count(value.get('hits'))}/{_count(value.get('n'))} · {_probability(value.get('frequency'))}" if value.get("n") else "—"


def _archive_detail(archive):
    week = archive["weeklyExtremes"]
    _table("Weekly extreme formation · weekday · archived",
           ("Extreme", "Window", *WEEKDAYS),
           ((side, scope, *map(_frequency, values)) for side, scope, *values in _weekly_archive(week)))
    st.caption("Rolling slices are descriptive. A historical mode does not predict when the next extreme will occur.")
    windows = {"Full archive": "full", "Latest archived sessions": "latest60", "Historical holdout": "holdout"}
    label = st.selectbox("Daily research slice", tuple(windows), key="workspace_silver_archive_daily_slice")
    daily = archive["daily"][windows[label]]
    highs = daily["extremes"]["high"]
    lows = daily["extremes"]["low"]
    _table("Daily extreme formation · market-center window",
           ("Window", "Highs", "Lows", "Median added range (USD/oz/hr)", "Samples"),
           ((name, _frequency(highs["marketWindows"].get(name)), _frequency(lows["marketWindows"].get(name)),
             _decimal(value.get("p50")), _count(value.get("n")))
            for name, value in daily["expansionPerHour"].items()))
    _table("Extreme formation by clock hour (ET)", ("Clock hour", "Highs", "Lows"),
           ((name, _frequency(highs["hourET"].get(name)), _frequency(lows["hourET"].get(name)))
            for name in dict.fromkeys((*highs["hourET"], *lows["hourET"]))))
    _table("Historical range after checkpoint · USD/oz (not today's remaining range)",
           ("Checkpoint", "Samples", "Median", "75th", "90th"),
           ((name, _count(v["n"]), *[_decimal(v.get(q)) for q in ("p50", "p75", "p90")])
            for name, v in daily["remainingRange"].items()))
    _table("Completed-period ranges · USD/oz", ("Horizon", "Sample", "Median", "75th", "90th"),
           ((name.title(), _count(v["n"]), *[_decimal(v.get(q)) for q in ("p50", "p75", "p90")])
            for name, v in archive["range"].items()))
    if auction := _mapping(archive.get("auctionArchive")):
        st.html('<h3>Historical auction example</h3>'
                f'<p>{_shown(auction.get("priceBasedState"))} · {_shown(auction.get("basis"))}</p>'
                f'<p>Confirmation: {_shown(auction.get("confirmation"))}</p>'
                f'<p>Challenge: {_shown(auction.get("challenge"))}</p>')
    events = [(event, v) for event, v in archive["events"].items() if v["eventsWithCompleteSession"] > 0]
    if events:
        _table("Retrospective event windows (thin cohorts; no release forecast)",
               ("Event", "Complete sessions", "30m pre median (USD/oz)", "30m post median (USD/oz)",
                "Daily high after", "Daily low after"),
               ((event, _count(v["eventsWithCompleteSession"]), _decimal(v["pre30Range"].get("p50")),
                 _decimal(v["post30Range"].get("p50")), _frequency(v["dailyHighAfter"]), _frequency(v["dailyLowAfter"]))
                for event, v in events))
    else:
        st.caption("No complete event-window observations in the selected cohort.")
    _table("Recovered historical retracements · USD/oz",
           ("Horizon", "Regime", "Subset", "n", "Median", "75th", "90th"),
           ((h, regime, sample, _count(part[key]["n"]),
             *[_decimal(part[key].get(q)) for q in ("p50", "p75", "p90")])
            for h, cohort in archive["trailing"].items() for regime, part in cohort.items()
            for sample, key in (("All recovered", "pullback"), ("Healthy", "healthyPullback"))
            if _mapping(part.get(key)).get("n", 0)))
    st.caption("Range/analog and trailing simulations are historical only. No operating reference was promoted.")
    # Retain distribution/checkpoint fidelity without exposing full archive files or paths.
    st.json(redact_for_display({
        "extremeCheckpoints": week.get("wednesdayTests"),
        "dominantExpansionHours": daily.get("dominantPerHour"),
        "remainingAfter09ETByPrefixRegime": daily.get("remainingAfter09ETByPrefixRegime"),
        "historicalEventDistributions": dict(events),
        "hypotheticalTrailing": archive["trailing"],
        "analogCheck": archive.get("analogCandidate"),
    }), expanded=False)


def _optional_hourly_archive(item):
    path = os.getenv("HARMONEXUS_SILVER_ARCHIVE_SNAPSHOT")
    if not path:
        return
    d = st.expander("Configured hourly archive · supplemental", expanded=False,
                    key="workspace_silver_hourly_archive", on_change="rerun")
    if not d.open:
        return
    with d:
        try:
            report = read_archive_snapshot(path)
            cutoff = _timestamp(report["observation"]["sourceAsOf"])
            if cutoff is None or cutoff > item.generated_at:
                raise ValueError("Hourly archive cutoff is not valid for this snapshot.")
            st.caption(f"Historical observations through {cutoff.astimezone(timezone.utc):%Y-%m-%d %H:%M UTC}. "
                       "Distances remain USD/oz, not broker points or operating stops.")
            st.json(redact_for_display({name: report.get(name) for name in (
                "weeklyExtremes", "dailyExtremes", "dailyRange", "weeklyRange", "expansion",
                "archiveAuctionExample", "dailyTrailing", "weeklyTrailing", "feedComparison",
            )}), expanded=False)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            st.info("The configured hourly archive is unavailable or fails its evidence checks.")


def render_historical(item: InstrumentIntelligence) -> None:
    if not _silver(item):
        st.info("Silver's spot archive, timing and retracement studies are not transferable to this instrument.")
        return
    report, sections = _archives_for(item)
    if not sections:
        st.info("No validated Silver archive closes are available for this snapshot.")
        _optional_hourly_archive(item)
        return
    st.html('<h2>Silver temporal intelligence</h2><p class="hbe-context">'
            'Historical spot bid observations; no forward probabilities, broker levels or live confirmations.</p>')
    name = st.selectbox("Silver archive cohort", tuple(sections), format_func=_ARCHIVES.__getitem__,
                        key="workspace_silver_archive_source")
    archive = sections[name]
    first, last = _timestamp(archive["first"]), _timestamp(archive["sourceAsOf"])
    st.caption(f"Archive range: {first.astimezone(timezone.utc):%Y-%m-%d} to "
               f"{last.astimezone(timezone.utc):%Y-%m-%d %H:%M UTC}. {archive['sessionScope']}. "
               f"Research digest: {report['archiveDigest'][:12]}. Cohorts are not pooled.")
    _table("Most frequent observed timing in this cohort", ("Historical extreme", "Peak window"),
           _timing_overview(archive))
    st.caption("Monthly extreme timing has not qualified in this spot archive. "
               "Completed-session distributions do not estimate today's remaining range.")
    d = st.expander("Timing, event regimes & retracement distributions", expanded=False,
                    key="workspace_silver_archive_distributions", on_change="rerun")
    if d.open:
        with d:
            try:
                _archive_detail(archive)
            except (KeyError, ValueError, TypeError, AttributeError):
                st.info("Some archived distributions are unavailable for the selected cohort.")
    _optional_hourly_archive(item)
