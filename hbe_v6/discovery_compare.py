"""Character 05 comparison. Published scores and research retain their units and clocks."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from itertools import combinations, islice
from math import isfinite
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import streamlit as st

from security_redaction import redact_text

from .analytics_relationships import Association, Authority, PairStudy, SourceMode, _association, relationship_summary
from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence
from .workspace_auction import summarize_auction
from .workspace_macro import WorkspaceMacro, _daily_state, _date, _num, _rows, build_workspace_macro
from .workspace_silver import _approved_trails

_DIRECTIONS = frozenset({"Bullish", "Bearish", "Neutral"})
_MODELED = EvidenceStatus.MODELED
_NY = ZoneInfo("America/New_York")
_UNAVAILABLE = "Unavailable"
_CONTROL = "v6_comparison_control"
_PREFERENCE = "v6_comparison_preference"
_STUDY_RELATIVE_UNITS = {"bps": "bp yield-change spread", "relative_return_pct": "% relative return"}
_DIRECT_CONFIRMED = "Published model alignment supports the thesis; not independent market confirmation."
_DIRECT_CONTRADICTED = "Published model alignment challenges the thesis; not independently observed."
_TREASURIES = frozenset({"US2Y", "US5Y", "US10Y", "US30Y"})


def _map(value):
    return value if isinstance(value, Mapping) else {}


def _text(value):
    return escape(redact_text(str(value)), quote=True)


def _number(value, low, high):
    return value if type(value) in (int, float) and low <= value <= high and isfinite(value) else None


def _known(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _timestamp(value):
    return value.astimezone(timezone.utc).strftime("%d %b %Y · %H:%M UTC") if _known(value) else _UNAVAILABLE


def _calendar_date(item):
    return item.generated_at.astimezone(_NY).date()


def _current(item: InstrumentIntelligence, evidence: Evidence):
    return (evidence.status is _MODELED and _known(evidence.published_at)
            and evidence.published_at <= item.generated_at and item.source_mode in ("live", "fixture", "demo"))


def _factor_labels(value, *, size=3):
    if not isinstance(value, Sequence) or isinstance(value, str):
        return ()
    out = []
    for raw in islice(value, 16):
        factor = _map(raw).get("factor")
        if isinstance(factor, str) and factor.strip() and factor not in out:
            out.append(factor[:80])
        if len(out) >= size:
            break
    return tuple(out)


def _silver_trails(item):
    approved = _approved_trails(item)
    if approved is None:
        return "No qualified instrument-specific trial is published."
    output = []
    for row in approved[1]["executive"]["rows"]:
        points = row["points"]
        bullish, bearish = points.get("Bullish"), points.get("Bearish")
        if bullish is not None and bearish is not None:
            output.append(f"{row['key'].title()} {bullish} bullish / {bearish} bearish points")
    return ("; ".join(output) + ". Historical only; assumed broker-point conversion, not a trailing stop."
            if output else "No qualified instrument-specific trail is published.")


def _catalysts(item, macro):
    if macro is None or macro.calendar_state not in ("covered", "coverage_ending") or macro.calendar_through is None:
        return "No verified, in-coverage catalyst schedule."
    events = [event for event in macro.calendar if event.status == "scheduled"
              and _known(event.at) and event.at >= item.generated_at
              and type(event.date) is date and event.date <= macro.calendar_through
              and event.channel != "U.S. cash-market session"]
    if not events:
        return "No dated, relevant scheduled catalyst in the verified window."
    return "; ".join(f"{event.label} · {event.date.isoformat()} {event.clock_et} · {event.channel}"
                     for event in sorted(events, key=lambda row: row.at)[:2])


def _volatility(item, macro):
    if macro is None:
        return "No instrument-specific volatility or dated broad reference attached."
    for reading in macro.references:
        if (reading.source == "FRED" and reading.series == "VIXCLS" and reading.unit == "index points"
                and reading.source_mode == item.source_mode and reading.state in ("published_daily", "publication_delay")
                and type(reading.observed_on) is date and reading.observed_on <= _calendar_date(item)
                and _number(reading.value, .001, 1000) is not None):
            return (f"Broad equity context only: VIX {reading.value:.2f} index points · "
                    f"{reading.observed_on.isoformat()} · {reading.state_label}. Not instrument volatility.")
    return "No instrument-specific volatility or qualified broad reference attached."


@dataclass(frozen=True)
class ComparisonReading:
    """Rendering-ready facts, not inputs to a composite or order."""
    symbol: str
    direction: str
    conviction: str
    confidence: str
    regime_age: str
    material_change: str
    drivers: str
    contradictions: str
    score_published: str
    evidence: str
    qualified_range: str
    volatility: str
    trend: str
    catalysts: str


def _macro_for(item: InstrumentIntelligence, macros: Mapping | None) -> WorkspaceMacro | None:
    macro = (macros or {}).get(item.instrument["id"])
    if (isinstance(macro, WorkspaceMacro) and macro.instrument == item.instrument["id"]
            and macro.source_mode == item.source_mode):
        return macro
    return None


def comparison_reading(item: InstrumentIntelligence, *, macro: WorkspaceMacro | None = None) -> ComparisonReading:
    fields = item.evidence
    score = fields["directional_score"]
    direction = fields["direction"]
    eligible = _current(item, score)

    def current(key):
        fact = fields[key]
        return fact.value if eligible and _current(item, fact) and fact.published_at == score.published_at else None

    bias = _number(_map(score.value).get("signed_calibrated"), -10, 10) if eligible else None
    confidence = _number(current("confidence"), 0, 100)
    age = _number(current("regime_age"), 1, 100_000)
    regime = current("regime")
    move = _map(current("material_changes"))
    delta = _number(move.get("calibrated_strength_delta"), -9, 9)
    change = (f"{'Material' if move['material'] else 'Not flagged as material'} · "
              f"{delta:+.1f} calibrated-strength points"
              if type(move.get("material")) is bool and delta is not None else _UNAVAILABLE)
    if eligible:
        evidence = "Published model" if item.source_mode == "live" else f"{item.source_mode.capitalize()} model"
    elif score.status is EvidenceStatus.MODELED:
        evidence = "Unqualified publication time"
    else:
        evidence = score.status.value.replace("_", " ").capitalize()
    range_note = summarize_auction(item)
    if range_note:
        range_note += f" Observed {_timestamp(fields['range_intelligence'].observed_at)}. Not normalized across instruments."
    else:
        range_note = "Stale; withheld." if fields["range_intelligence"].status is EvidenceStatus.STALE else (
            "No aligned closed-bar range in this instrument's own published units.")
    macro = _macro_for(item, {item.instrument["id"]: macro})
    reading = current("direction")
    return ComparisonReading(
        str(item.instrument["display_symbol"]), reading if isinstance(reading, str) and reading in _DIRECTIONS else _UNAVAILABLE,
        (f"{bias:+.1f}" if bias else "0.0") + "/10" if bias is not None else _UNAVAILABLE,
        f"{confidence:g}%" if confidence is not None else _UNAVAILABLE,
        (f"{regime} · {int(age)} trading day{'s' if age != 1 else ''}"
         if isinstance(regime, str) and age is not None and int(age) == age else _UNAVAILABLE),
        change, " · ".join(_factor_labels(current("primary_drivers"))) or _UNAVAILABLE,
        " · ".join(_factor_labels(current("material_contradictions"))) or "No qualified contradiction attached",
        _timestamp(score.published_at), evidence, range_note, _volatility(item, macro), _silver_trails(item),
        _catalysts(item, macro),
    )


@dataclass(frozen=True)
class ComparativePair:
    left: str
    right: str
    alignment: str
    divergence: str
    published_score_r: float | None
    published_score_n: int | None
    published_lead: str
    published_on: date | None
    research_corr: float | None
    research_n: int | None
    research_relative: str
    research_lead: str
    research_known_at: datetime | None


@dataclass(frozen=True)
class TreasuryPair:
    left: str
    right: str
    association: Association
    first_date: date
    latest_start: date
    latest_date: date
    latest_relative_bp: float
    freshness: str


def treasury_change_pairs(items, frames) -> tuple[TreasuryPair, ...]:
    """FRED dated history is descriptive; a current pull is not a point-in-time vintage."""
    items = tuple(item for item in items if item.instrument["id"] in _TREASURIES)
    if (len(items) < 2 or any(item.source_mode != "live" or item.generated_at != items[0].generated_at
                             for item in items)):
        return ()
    now = items[0].generated_at
    today = _calendar_date(items[0])
    start = today - timedelta(days=90)
    readings = {}
    for row in _rows(frames, "FRED_Raw"):
        day = _date(row.get("Date"))
        # No same-day time, no vintage history: do not claim an intraday
        # publication or use the current day in the comparison.
        if row.get("Source") != "FRED" or day is None or not start <= day < today or day.weekday() >= 5:
            continue
        for symbol in _TREASURIES:
            value = _num(row.get(symbol), -100, 100)
            if value is not None:
                readings.setdefault(day, {}).setdefault(symbol, set()).add(value)
    days = sorted(readings)
    result = []
    for left, right in combinations((item.instrument["id"] for item in items), 2):
        matched = []
        for a, b in zip(days, days[1:]):
            if (b-a).days > 5:
                continue
            cells = (readings[a].get(left, ()), readings[b].get(left, ()),
                     readings[a].get(right, ()), readings[b].get(right, ()))
            if all(len(cell) == 1 for cell in cells):
                l1, l2, r1, r2 = (next(iter(cell)) for cell in cells)
                matched.append((a, b, round((l2-l1)*100, 6), round((r2-r1)*100, 6)))
        if len(matched) >= 30:
            last = matched[-1]
            result.append(TreasuryPair(
                left, right, _association(tuple((a, b) for _, _, a, b in matched)),
                matched[0][0], last[0], last[1], last[2]-last[3], _daily_state(last[1], now),
            ))
    return tuple(result)


def _simultaneous_model(a, b):
    if a.generated_at != b.generated_at or a.source_mode != b.source_mode:
        return None
    a_dir, b_dir = a.evidence["direction"], b.evidence["direction"]
    if not _current(a, a_dir) or not _current(b, b_dir) or a_dir.published_at != b_dir.published_at:
        return None
    if a_dir.value in ("Bullish", "Bearish") and b_dir.value in ("Bullish", "Bearish"):
        return ("Same model direction" if a_dir.value == b_dir.value else "Opposing model directions",
                a_dir.published_at)
    return None


def _published_pair(a, b, macros):
    """Collapse equal reciprocal observations and reject conflicting duplicates."""
    observed, modeled = set(), set()
    for item, peer, orientation in ((a, b, 1), (b, a, -1)):
        macro = _macro_for(item, macros)
        if macro is None:
            continue
        for reading in macro.relations:
            if reading.instrument != peer.instrument["id"]:
                continue
            if reading.thesis_read in (_DIRECT_CONFIRMED, _DIRECT_CONTRADICTED):
                modeled.add(reading.thesis_read)
            r = _number(reading.historical_r, -1, 1)
            n, lag, stamp = reading.historical_samples, reading.historical_lag, reading.history_as_of
            if (r is not None and abs(r) >= .35 and type(n) is int and 30 <= n <= 20_000
                    and type(lag) is int and 1 <= abs(lag) <= 5 and type(stamp) is date
                    and stamp <= min(_calendar_date(a), _calendar_date(b))):
                observed.add((r, n, orientation*lag, stamp))
    return (next(iter(observed)) if len(observed) == 1 else (None, None, None, None),
            next(iter(modeled)) if len(modeled) == 1 else None)


def _return_study(a, b, studies):
    now = min(a.generated_at, b.generated_at)
    matched = []
    identity = {a.instrument["id"], b.instrument["id"]}
    for study in studies:
        if (not isinstance(study, PairStudy) or {study.left, study.right} != identity
                or study.mode is not SourceMode.HISTORICAL or study.status != "research_only"
                or study.authority is not Authority.EMPIRICAL_RESEARCH):
            continue
        times = tuple(point.known_at for point in study.rolling)
        if (not times or any(not _known(time) or time > now for time in times)
                or _number(study.holdout.correlation, -1, 1) is None or type(study.holdout.n) is not int
                or study.holdout.n < 2):
            continue
        matched.append((study, max(times)))
    if len(matched) != 1:
        return None, None
    return matched[0]


def comparison_pairs(items, *, macros=None, pair_studies: Iterable[PairStudy] = ()) -> tuple[ComparativePair, ...]:
    """Keep lagged score associations separate from same-interval holdout return correlations."""
    studies = tuple(islice(pair_studies, 100))
    output = []
    for a, b in combinations(items, 2):
        left, right = a.instrument["id"], b.instrument["id"]
        (r, n, lag, stamped), direct = _published_pair(a, b, macros)
        simultaneous = _simultaneous_model(a, b)
        alignment = "No simultaneous qualified model directions."
        if simultaneous:
            mode = "Published model" if a.source_mode == "live" else f"{a.source_mode.capitalize()} model"
            alignment = f"{simultaneous[0]} · {mode} · {_timestamp(simultaneous[1])}. Not market confirmation."
        divergence = "No qualified material pair divergence attached."
        if direct == _DIRECT_CONTRADICTED and a.source_mode == b.source_mode == "live":
            divergence = direct
        elif direct == _DIRECT_CONFIRMED and a.source_mode == b.source_mode == "live":
            alignment += f" {direct}" if simultaneous else ""
            if not simultaneous:
                alignment = direct
        published_lead = _UNAVAILABLE
        if lag is not None:
            leader, follower = (left, right) if lag > 0 else (right, left)
            published_lead = f"{leader} led {follower} by {abs(lag)} synchronized score observation(s)."
        study, known_at = _return_study(a, b, studies)
        relative = "No compatible, synchronized market-return series attached."
        lead = _UNAVAILABLE
        rr, rn = None, None
        if study is not None:
            rr, rn = study.holdout.correlation, study.holdout.n
            unit = _STUDY_RELATIVE_UNITS.get(study.holdout.relative_unit)
            value = _number(study.holdout.relative_change, -1e280, 1e280)
            if unit and value is not None:
                # Display the delivered order (right/left price-relative returns are not simple negation).
                relative = f"{study.left} vs {study.right} · {value:+.4g} {unit} over matched holdout intervals."
            if study.lag_finding and study.lag_finding.evaluation == "holdout_supported_research":
                lead = relationship_summary(study)
            if study.relationship_stability == "sign_reversal":
                divergence += " Return association reversed sign across historical cohorts, not a current confirmation."
        output.append(ComparativePair(left, right, alignment, divergence, r, n, published_lead, stamped,
                                      rr, rn, relative, lead, known_at))
    return tuple(output)


def _table(title, headers, rows):
    head = "".join(f'<th scope="col">{_text(label)}</th>' for label in headers)
    body = "".join(f'<tr><th scope="row">{_text(cells[0])}</th>'
                   + "".join(f"<td>{_text(cell)}</td>" for cell in cells[1:]) + "</tr>" for cells in rows)
    name = _text(title)
    st.html(f'<section class="hbe-table-scroll" tabindex="0" role="region" aria-label="{name}">'
            f'<table class="hbe-table"><caption>{name}</caption><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></section>')


def _remember():
    st.session_state[_PREFERENCE] = st.session_state[_CONTROL]


def _open_controls(items, on_open):
    cols = st.columns(len(items))
    for col, item in zip(cols, items):
        symbol = str(item.instrument["id"])
        label = f"Open {symbol} workspace"
        with col:
            if on_open:
                st.button(label, key=f"v6_compare_open_{symbol}", on_click=on_open, args=(symbol,),
                          width="stretch")
            else:
                route = urlencode({"view": "instrument", "instrument": symbol})
                st.html(f'<a href="?{_text(route)}" target="_self">{_text(label)}</a>')


def _matrix(ids, pairs, *, research: bool):
    known = {frozenset((row.left, row.right)): row for row in pairs}
    def cell(a, b):
        pair = known.get(frozenset((a, b)))
        if not pair or a == b:
            return "—"
        r = pair.research_corr if research else pair.published_score_r
        n = pair.research_n if research else pair.published_score_n
        return f"{r:+.2f} (n={n:,})" if r is not None and n is not None else _UNAVAILABLE

    name = "Synchronized market-return holdout r" if research else "Published lagged score-history r"
    _table(name, ("Instrument", *ids), ((left, *(cell(left, right) for right in ids)) for left in ids))


def render_comparative_intelligence(snapshot, *, active_id=None, macros=None, on_open=None,
                                    pair_studies=(), frames=None, runtime=None):
    st.html('<header class="hbe-briefing-heading"><p class="hbe-eyebrow">SIDE-BY-SIDE REVIEW</p>'
            '<h1>Comparative Intelligence</h1><p class="hbe-context">'
            'Compare published model readings, instrument-scoped references, and legitimate paired evidence.</p></header>')
    options = list(snapshot)
    if not options:
        st.info("No registry-backed instruments are available to compare.")
        return
    seed = list(dict.fromkeys(key for key in ("XAGUSD", active_id, "GOLD") if key in snapshot))[:2]
    if _CONTROL not in st.session_state:
        saved = st.session_state.get(_PREFERENCE, seed or options[:2])
        st.session_state[_CONTROL] = [key for key in saved if key in snapshot][:4]
    selected = st.multiselect("Instruments to compare", options, max_selections=4, key=_CONTROL, on_change=_remember)
    if not selected:
        st.info("Select up to four instruments to compare.")
        return
    items = [snapshot[key] for key in selected]
    if macros is None:
        macros = {key: build_workspace_macro(snapshot[key], snapshot, runtime=runtime, frames=frames)
                  for key in selected}
    _open_controls(items, on_open)
    readings = [comparison_reading(item, macro=_macro_for(item, macros)) for item in items]
    _table("Comparable published readings", ("Measure", *selected), (
        (name, *(getattr(row, column) for row in readings)) for name, column in (
            ("Direction", "direction"), ("Calibrated bias", "conviction"), ("Confidence", "confidence"),
            ("Regime / age", "regime_age"), ("Score publication", "score_published"),
            ("Evidence scope", "evidence"), ("Material change", "material_change"),
            ("Primary drivers", "drivers"), ("Contradictions", "contradictions"),
        )
    ))
    _table("Instrument-scoped evidence", ("Reference", *selected), (
        (name, *(getattr(row, column) for row in readings)) for name, column in (
            ("Range development", "qualified_range"), ("Volatility context", "volatility"),
            ("Trend preservation", "trend"), ("Upcoming catalysts", "catalysts"),
        )
    ))
    st.caption("Calibrated scores share a model scale, not an expected-return scale. Prices, range widths, "
               "and trail points retain their own instrument units; they are not compared, ranked, or converted here.")
    from .intelligence_exports import export_comparison, render_export_button

    render_export_button(export_comparison(items, macros=macros, pair_studies=pair_studies, frames=frames),
                         key="v6_export_comparison", label="Download comparison")
    st.subheader("Cross-Asset Relationships")
    if len(items) < 2:
        st.info("Select at least two instruments to review relationship evidence.")
        return
    pairs = comparison_pairs(items, macros=macros, pair_studies=pair_studies)
    _table("Model alignment, material divergence and relative strength",
           ("Pair", "Model alignment", "Material divergence", "Relative strength"),
           ((f"{row.left} / {row.right}", row.alignment, row.divergence, row.research_relative) for row in pairs))
    if any(row.published_score_r is not None for row in pairs):
        _matrix(selected, pairs, research=False)
        st.caption("Published lagged score-history association. It is not same-interval return correlation or causation.")
    else:
        st.info("No qualified pair-specific score-history association is published for these instruments.")
    if any(row.research_corr is not None for row in pairs):
        _matrix(selected, pairs, research=True)
        st.caption("Same-interval synchronized market-return or yield-change holdout research, not live correlation. "
                   "No raw prices were correlated and no missing intervals were filled.")
    else:
        st.info("No authorized synchronized market-return or yield-change holdout is attached. "
                "Price-relative strength and market-return correlation remain unavailable.")
    treasury = treasury_change_pairs(items, frames)
    if treasury:
        st.markdown("#### Observed Treasury relationships")
        positions = {(pair.left, pair.right): pair for pair in treasury}

        def treasury_cell(left, right):
            pair = positions.get((left, right)) or positions.get((right, left))
            return (f"{pair.association.correlation:+.2f} · n={pair.association.n}"
                    if pair and pair.association.correlation is not None else "—")

        ids = [symbol for symbol in selected if symbol in _TREASURIES]
        _table("FRED matched yield changes · descriptive correlation", ("Tenor", *ids),
               ((left, *(treasury_cell(left, right) for right in ids)) for left in ids))
        _table("Treasury change comparison and freshness",
               ("Pair", "Matched window", "Change agreement", "Latest change spread · left minus right",
                "Latest matched interval", "Reference status"),
               ((f"{row.left} / {row.right}", f"{row.first_date} → {row.latest_date}",
                 f"{row.association.agreement:.0%} of {row.association.nonflat} non-flat pairs"
                 if row.association.agreement is not None else _UNAVAILABLE,
                 f"{row.latest_relative_bp:+g} bp", f"{row.latest_start} → {row.latest_date}",
                 row.freshness.replace("_", " ")) for row in treasury))
        st.caption("Trailing 90 calendar days of already-published FRED references; at least 30 matched changes per pair. "
                   "No interpolation, forecast, vintage reconstruction, or directional override.")
    elif sum(symbol in _TREASURIES for symbol in selected) >= 2:
        st.info("Treasury comparison requires at least 30 synchronized FRED yield changes per pair.")
    if any(row.published_score_r is not None or row.research_corr is not None for row in pairs):
        _table("Lead–lag and relationship freshness", ("Pair", "Published score lead", "Cache date",
                                                        "Research lead", "Latest matched publication"),
               ((f"{row.left} / {row.right}", row.published_lead, row.published_on.isoformat() if row.published_on else _UNAVAILABLE,
                 row.research_lead, _timestamp(row.research_known_at)) for row in pairs))
