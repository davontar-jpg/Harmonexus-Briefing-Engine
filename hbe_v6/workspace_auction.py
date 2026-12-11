"""Character 03 Price & Auction. Read qualified evidence; never fetch or execute."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from itertools import islice
from math import isfinite
from pathlib import Path
import re
import sqlite3

from security_redaction import redact_text
from silver_candle_store import HISTDATA, aggregate
from silver_temporal import Bar

from .contracts import Evidence, EvidenceStatus, InstrumentIntelligence
from .terminal_visual import TOKENS, plotly_terminal_layout


UTC = timezone.utc
XAG = "XAGUSD"
_UNIT = "USD/troy oz"
_MINS = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}
_LONG_PERIODS = {"Daily": (23, 25), "Weekly": (120, 173), "Monthly": (24 * 27, 24 * 32)}
_LIVE = {"biquote": "indicative OTC midpoint", "OANDA": "spot-referenced midpoint"}
_HISTORICAL_BASIS = "historical bid"
_SYNTHETIC = "Synthetic V6 fixture"
_AGE = timedelta(minutes=20)
_MAX_BARS = 320
_MAX_ARCHIVE_SOURCE_BARS = 30_000
_KNOWN_HEALTH = {
    "US2Y": "U.S. Treasury 2Y", "US10Y": "U.S. Treasury 10Y", "REAL10Y": "U.S. real 10Y",
    "VIXCLS": "VIX", "shadow": "Silver gauges (shadow)", "factors": "Silver factor observations",
    "calendar": "Official release calendar",
}
_HEALTH_STATES = {
    "published_daily": "Published daily", "publication_delay": "One scheduled update behind",
    "stale": "Stale at publication", "missing": "Unavailable", "shadow_current": "Shadow fresh at publication",
    "factor_observation": "Published factor, not OHLC", "covered": "Coverage published",
    "verification_due": "Official dates due for review", "coverage_ending": "Coverage ending", "expired": "Coverage expired",
}
_GAUGE = re.compile(
    r"^(COPX|REMX|GRID|USDCHF|DBB|TAN) · ([^·\r\n]{1,110}) · "
    r"(supportive|challenging|neutral) in shadow context \((\d{4}-\d{2}-\d{2})\)\.$"
)


@dataclass(frozen=True, slots=True)
class Candle:
    opens_at: datetime
    closes_at: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True, slots=True)
class CandleSeries:
    """A bounded chart offer from an existing, independently authorized reader.

    `private_display_authorized` is an application-side decision, never inferred
    from a vendor name or a workbook cell. The normal workbook supplies no offers.
    """

    instrument: str
    resolution: str
    provider: str
    basis: str
    unit: str
    mode: str
    private_display_authorized: bool
    candles: tuple[Candle, ...]


def _map(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _utc(value) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(UTC)
    return None


def _day(value) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _number(value, *, minimum=0, maximum=100_000) -> float | None:
    if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
        return None
    return float(value)


def _quote(value) -> float | None:
    return _number(value, minimum=1e-8)


def _bar_valid(bar: Candle, now: datetime, resolution: str) -> bool:
    if not isinstance(bar, Candle):
        return False
    start, end = _utc(bar.opens_at), _utc(bar.closes_at)
    if not start or not end or not now >= end > start:
        return False
    if resolution in _MINS:
        minutes = _MINS[resolution]
        if (end - start != timedelta(minutes=minutes) or start.microsecond
                or int(start.timestamp()) % (minutes * 60)):
            return False
    elif resolution in _LONG_PERIODS:
        shortest, longest = _LONG_PERIODS[resolution]
        if not timedelta(hours=shortest) <= end - start <= timedelta(hours=longest):
            return False
    else:
        return False
    return (all(_quote(v) is not None for v in (bar.open, bar.high, bar.low, bar.close))
            and bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high)


def _live_source(snapshot: InstrumentIntelligence, fact: Evidence) -> str | None:
    if snapshot.source_mode != "live" or snapshot.instrument["id"] != XAG or fact.status is not EvidenceStatus.OBSERVED:
        return None
    now, observed = _utc(snapshot.generated_at), _utc(fact.observed_at)
    if not now or not observed or not timedelta() <= now - observed <= _AGE:
        return None
    for provenance in fact.provenance:
        if provenance.artifact == "HEL_035_Runtime" and provenance.reference == "operational_intelligence.auction":
            for provider, basis in _LIVE.items():
                if provenance.source == f"{provider} / V5 live auction input" and _map(fact.value).get("basis") == basis:
                    return provider
    return None


def validate_series(snapshot: InstrumentIntelligence, series: CandleSeries) -> bool:
    """Check asset/provider/unit, claim scope, clock, completion and OHLC integrity."""
    if (not isinstance(series, CandleSeries) or series.private_display_authorized is not True
            or series.instrument != snapshot.instrument["id"] or series.instrument != XAG or series.unit != _UNIT
            or not isinstance(series.resolution, str)
            or not isinstance(series.candles, tuple) or not 2 <= len(series.candles) <= _MAX_BARS):
        return False
    now = _utc(snapshot.generated_at)
    if now is None:
        return False
    if series.mode == "fixture":
        eligible = (snapshot.source_mode == "fixture" and series.provider == _SYNTHETIC
                    and series.basis == "synthetic midpoint" and series.resolution in _MINS)
    elif series.mode == "archive":
        # Loopback opt-in reader permits one established private retained source.
        # It is never promoted to the live mark or joined to a different provider.
        eligible = (snapshot.source_mode in ("archive", "live") and series.provider == HISTDATA
                    and series.basis == _HISTORICAL_BASIS and series.resolution in _MINS)
    elif series.mode == "live":
        fact = snapshot.evidence["price_observation"]
        provider = _live_source(snapshot, fact)
        eligible = (provider is not None and provider == series.provider and series.basis == _LIVE[provider]
                    and (series.resolution in _MINS or series.resolution in _LONG_PERIODS))
        if eligible:
            final = series.candles[-1]
            mark = _quote(_map(fact.value).get("price"))
            # Intraday close must match the published source. A completed
            # higher period may end earlier; it is not labeled a live quote.
            close = _utc(final.closes_at) if isinstance(final, Candle) else None
            eligible = bool(close and fact.observed_at and close <= fact.observed_at and mark is not None)
            if eligible and series.resolution == "M5":
                eligible = close == fact.observed_at and _quote(final.close) == mark
    else:
        eligible = False
    if not eligible:
        return False
    last = None
    for bar in series.candles:
        if not _bar_valid(bar, now, series.resolution):
            return False
        if last is not None and bar.opens_at < last:
            return False
        last = bar.closes_at
    return True


def read_private_silver_history(
    path: str | Path, *, as_of: datetime, private_display_authorized: bool = False,
) -> tuple[CandleSeries, ...]:
    """Read the established HistData store only on explicit local permission.

    The caller must enforce an operator-only loopback launch. No paths or
    underlying values are exposed as diagnostics. No source is fetched or written.
    """
    end = _utc(as_of)
    if private_display_authorized is not True or end is None:
        return ()
    try:
        source = Path(path).resolve(strict=True)
        if source.suffix.casefold() not in (".sqlite", ".sqlite3", ".db") or not source.is_file():
            return ()
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            stamp = db.execute(
                "SELECT digest FROM imports WHERE provider = ? AND n > 0 AND first_epoch <= last_epoch "
                "ORDER BY last_epoch DESC LIMIT 1", (HISTDATA,),
            ).fetchone()
            if stamp is None or not isinstance(stamp[0], str) or not re.fullmatch(r"[a-f0-9]{64}", stamp[0]):
                return ()
            rows = db.execute(
                "SELECT epoch,o,h,l,c FROM candles WHERE provider = ? AND minutes = 1 AND epoch <= ? "
                "ORDER BY epoch DESC LIMIT ?", (HISTDATA, int(end.timestamp()) - 60, _MAX_ARCHIVE_SOURCE_BARS),
            ).fetchall()
        bars = []
        last = None
        for epoch, opened, high, low, close in reversed(rows):
            start = datetime.fromtimestamp(epoch, UTC)
            if (type(epoch) is not int or epoch % 60 or last is not None and start <= last
                    or not all(_quote(v) is not None for v in (opened, high, low, close))
                    or not low <= min(opened, close) <= max(opened, close) <= high):
                return ()
            bars.append(Bar(start, opened, high, low, close))
            last = start
    except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
        return ()
    result = []
    for resolution, minutes in _MINS.items():
        packed = tuple(
            Candle(bar.start, bar.start + timedelta(minutes=minutes), bar.open, bar.high, bar.low, bar.close)
            for bar in aggregate(bars, 1, minutes)[-_MAX_BARS:]
        )
        if len(packed) >= 2:
            result.append(CandleSeries(XAG, resolution, HISTDATA, _HISTORICAL_BASIS, _UNIT, "archive", True, packed))
    return tuple(result)


def fixture_candle_series(snapshot: InstrumentIntelligence) -> tuple[CandleSeries, ...]:
    """Exercise the real chart pipeline only in an explicitly synthetic fixture."""
    if snapshot.source_mode != "fixture" or snapshot.instrument["id"] != XAG:
        return ()
    end = _utc(snapshot.generated_at)
    if end is None:
        return ()
    reading = snapshot.evidence["price_observation"]
    center = _quote(_map(reading.value).get("price"))
    if reading.status is not EvidenceStatus.MODELED or center is None:
        return ()
    output = []
    for name in ("M5", "M15"):
        minutes = _MINS[name]
        close = datetime.fromtimestamp(int(end.timestamp()) // (minutes * 60) * minutes * 60, UTC)
        bars = []
        for index in range(24):
            start = close - timedelta(minutes=(24 - index) * minutes)
            o = round(center + (index % 7 - 3) * 0.018, 3)
            c = round(center + ((index * 2 + 1) % 7 - 3) * 0.016, 3)
            bars.append(Candle(start, start + timedelta(minutes=minutes), o, max(o, c) + 0.025,
                               min(o, c) - 0.021, c))
        output.append(CandleSeries(XAG, name, _SYNTHETIC, "synthetic midpoint", _UNIT, "fixture", True, tuple(bars)))
    return tuple(output)


def _visible_ranges(snapshot: InstrumentIntelligence) -> dict:
    fields = snapshot.evidence
    price, ranges, extremes = (fields[k] for k in ("price_observation", "range_intelligence", "extreme_intelligence"))
    current = (_live_source(snapshot, price) is not None
               and ranges.status is extremes.status is EvidenceStatus.OBSERVED)
    preview = (snapshot.source_mode == "fixture" and snapshot.instrument["id"] == XAG
               and price.status is ranges.status is extremes.status is EvidenceStatus.MODELED)
    if (not (current or preview) or price.observed_at is None
            or not price.observed_at == ranges.observed_at == extremes.observed_at):
        return {}
    if current and (price.provenance != ranges.provenance or price.provenance != extremes.provenance):
        return {}
    market, range_data, extreme_data = map(_map, (price.value, ranges.value, extremes.value))
    mark, basis = _quote(market.get("price")), range_data.get("basis")
    if (mark is None or basis not in ("UTC calendar windows", "provider-defined windows")
            or extreme_data.get("basis") != basis
            or any(q.get("unit") != _UNIT for q in (market, range_data, extreme_data))):
        return {}
    output = {"mode": "live" if current else "fixture", "stamp": price.observed_at, "mark": mark, "basis": basis}
    for name in ("daily", "weekly"):
        day = _map(extreme_data.get(name))
        lo, hi = _map(day.get("low")), _map(day.get("high"))
        low, high, width = _quote(lo.get("value")), _quote(hi.get("value")), _number(range_data.get(name))
        ltime, htime = _utc(lo.get("bar_open_at")), _utc(hi.get("bar_open_at"))
        if (None not in (low, high, width, ltime, htime) and ltime < price.observed_at and htime < price.observed_at
                and low <= mark <= high and abs(high - low - width) <= 1e-6):
            output[name] = (low, high, width, ltime, htime)
    return output if "daily" in output else {}


def _prior_boundary(snapshot: InstrumentIntelligence, ranges: Mapping) -> dict:
    evidence = snapshot.evidence["auction_intelligence"]
    price = snapshot.evidence["price_observation"]
    if evidence.observed_at is None or evidence.observed_at != ranges.get("stamp"):
        return {}
    if ranges["mode"] == "live" and evidence.provenance != price.provenance:
        return {}
    value = _map(evidence.value)
    raw = _map(value.get("prior_boundary"))
    when, lo, hi = _day(raw.get("day")), _quote(raw.get("low")), _quote(raw.get("high"))
    current_day = ranges["stamp"].date()
    same_utc_day = when == current_day and ranges["basis"] == "UTC calendar windows"
    if (evidence.status is not EvidenceStatus.MODELED or raw.get("unit") != _UNIT
            or value.get("verified_order_book") is not False or value.get("basis") != ranges["basis"]
            or when is None or when > current_day or same_utc_day or lo is None or hi is None or hi < lo):
        return {}
    return {"date": when, "low": lo, "high": hi,
            "acceptance": value.get("acceptance"),
            "label": "Prior UTC day" if ranges["basis"] == "UTC calendar windows" else "Prior session"}


def summarize_auction(snapshot: InstrumentIntelligence) -> str | None:
    """Concise foreground: measured range, not a directional or liquidity forecast."""
    data = _visible_ranges(snapshot)
    if not data:
        return None
    low, high, width, *_ = data["daily"]
    window = "UTC day" if data["basis"] == "UTC calendar windows" else "provider session"
    mode = "Verified closed-bar" if data["mode"] == "live" else "Synthetic preview"
    return f"{mode} {window} range: {low:.3f}–{high:.3f} USD/oz (width {width:.3f})."


def _runtime_context(snapshot: InstrumentIntelligence, runtime: Mapping | None) -> Mapping:
    packet = _map(runtime)
    if (snapshot.instrument["id"] != XAG or snapshot.runtime_id is None or packet.get("runtime_id") != snapshot.runtime_id
            or packet.get("runtime_version") != "HEL-035.runtime.1.0.0" or packet.get("target_instrument") != XAG):
        return {}
    op = _map(packet.get("operational_intelligence"))
    stamp = _utc(op.get("asOf"))
    if op.get("schema") != "harmonexus.operational-auction.v1" or stamp is None or stamp > snapshot.generated_at:
        return {}
    return op


def _runtime_fresh_auction(snapshot: InstrumentIntelligence, op: Mapping) -> Mapping:
    price = snapshot.evidence["price_observation"]
    provider = _live_source(snapshot, price)
    auction = _map(op.get("auction"))
    if (provider is None or auction.get("instrument") != XAG or auction.get("environment") != "live"
            or auction.get("provider") != provider or auction.get("state") != "current_verified_observation"
            or _utc(auction.get("observedAt")) != price.observed_at or _utc(op.get("asOf")) != price.published_at):
        return {}
    return auction


def _event_markers(values: Iterable, first: datetime, last: datetime) -> list[tuple[datetime, str]]:
    output = []
    for raw in islice(values, 12):
        if isinstance(raw, Mapping):
            occurred, label, status = _utc(raw.get("at")), raw.get("label"), raw.get("status")
        else:
            # WorkspaceMacro supplies a filtered, instrument-scoped InstrumentEvent.
            occurred = _utc(getattr(raw, "at", None))
            label, status = getattr(raw, "label", None), getattr(raw, "status", None)
        if (status in ("scheduled", "confirmed") and occurred is not None and first <= occurred <= last
                and isinstance(label, str) and 0 < len(label) <= 110):
            output.append((occurred, "Scheduled: " + label))
    return output


def candle_figure(snapshot: InstrumentIntelligence, series: CandleSeries, *, catalysts: Iterable = ()):
    """Build a Plotly candlestick figure without network, uploads, or export controls."""
    import plotly.graph_objects as go

    if not validate_series(snapshot, series):
        raise ValueError("OHLC series is not qualified for this workspace.")
    bars = series.candles
    iso = lambda stamp: stamp.astimezone(UTC).replace(tzinfo=None).isoformat()  # Chart axis explicitly UTC.
    display = lambda number: f"{number:.4f}"
    fig = go.Figure(go.Candlestick(
        x=[iso(c.opens_at) for c in bars],
        open=[c.open for c in bars], high=[c.high for c in bars], low=[c.low for c in bars], close=[c.close for c in bars],
        increasing_line_color=TOKENS["bullish"], decreasing_line_color=TOKENS["bearish"],
        hoverinfo="text", hovertext=[
            f"{iso(c.opens_at).replace('T', ' ')} UTC<br>Open {display(c.open)} · High {display(c.high)}<br>"
            f"Low {display(c.low)} · Close {display(c.close)} {_UNIT}" for c in bars
        ],
        name=series.resolution,
    ))
    fig.update_layout(**plotly_terminal_layout())
    fig.update_layout(height=396, showlegend=False, uirevision=f"{series.instrument}:{series.mode}:{series.resolution}")
    fig.update_xaxes(title_text="Bar opens (UTC)", rangeslider_visible=False, type="date")
    fig.update_yaxes(title_text=_UNIT, tickformat=".3f", fixedrange=False)

    # A current overlay is anchored to the independently verified snapshot and
    # may not be drawn over historical, synthetic, or different-provider bars.
    if series.mode == "live":
        data = _visible_ranges(snapshot)
        resolution_span = bars[-1].closes_at - bars[-1].opens_at
        if data and bars[0].opens_at <= data["stamp"] <= bars[-1].closes_at + resolution_span:
            levels: dict[float, list[str]] = {}
            for period in ("daily", "weekly"):
                if period in data:
                    lo, hi, *_ = data[period]
                    levels.setdefault(lo, []).append(f"{period.title()} low")
                    levels.setdefault(hi, []).append(f"{period.title()} high")
            prior = _prior_boundary(snapshot, data)
            if prior:
                levels.setdefault(prior["low"], []).append(prior["label"] + " low")
                levels.setdefault(prior["high"], []).append(prior["label"] + " high")
            for y, labels in levels.items():
                fig.add_hline(y=y, line_color=TOKENS["neutral"], line_width=1, line_dash="dot",
                              annotation_text=" / ".join(labels), annotation_position="top right")
            if data["basis"] == "UTC calendar windows":
                start = datetime.combine(data["stamp"].date(), time.min, tzinfo=UTC)
                start = max(start, bars[0].opens_at)
                finish = min(data["stamp"], bars[-1].closes_at)
                if start < finish:
                    lo, hi = data["daily"][:2]
                    fig.add_shape(type="rect", x0=iso(start), x1=iso(finish), y0=lo, y1=hi,
                                  fillcolor="rgba(150,164,182,0.08)", line_width=0, layer="below")
        for occurred, label in _event_markers(catalysts, bars[0].opens_at, bars[-1].closes_at):
            fig.add_shape(type="line", x0=iso(occurred), x1=iso(occurred), y0=0, y1=1, yref="paper",
                          line={"color": TOKENS["identity"], "width": 1, "dash": "dot"})
            fig.add_annotation(x=iso(occurred), y=1, yref="paper", text=_h(label), showarrow=False, yanchor="bottom")
    return fig


def _h(value) -> str:
    return escape(redact_text(value), quote=True)


def _stamp(value) -> str:
    value = _utc(value)
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "Unavailable"


def _table(name: str, headers: tuple, rows: Iterable[tuple]) -> str:
    header = "".join(f'<th scope="col">{_h(label)}</th>' for label in headers)
    body = "".join("<tr>" + "".join(
        f'<th scope="row">{_h(x)}</th>' if index == 0 else f"<td>{_h(x)}</td>"
        for index, x in enumerate(row)
    ) + "</tr>" for row in rows)
    return (f'<div class="hbe-table-scroll" role="region" aria-label="{_h(name)}" tabindex="0">'
            f'<table class="hbe-table"><caption>{_h(name)}</caption><thead><tr>{header}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def _range_gauges(ranges: Mapping) -> str:
    result = []
    for name in ("daily", "weekly"):
        if name not in ranges:
            continue
        low, high, width, low_at, high_at = ranges[name]
        mark = ranges["mark"]
        window = ("UTC day" if name == "daily" else "UTC week") if ranges["basis"] == "UTC calendar windows" else name.title()
        kind = "Observed" if ranges["mode"] == "live" else "Synthetic preview"
        title = f"{kind} {window} range · {width:.3f} USD/oz"
        axis = ""
        if high > low:
            position = 20 + 960 * (mark - low) / (high - low)
            axis = (f'<svg width="100%" height="34" viewBox="0 0 1000 34" preserveAspectRatio="none" '
                    f'role="img" aria-label="{_h(f"{window}; low {low:.3f}, midpoint {mark:.3f}, high {high:.3f} USD/oz")}">'
                    '<path class="hx-range-track" d="M 20 17 H 980" vector-effect="non-scaling-stroke" />'
                    f'<path class="hx-range-marker" d="M {position:.3f} 5 V 29" vector-effect="non-scaling-stroke" /></svg>')
        result.append(
            f'<figure class="hx-range"><figcaption>{_h(title)}</figcaption>{axis}'
            f'<div class="hx-range-labels"><span>Low <b class="hbe-numeric">{low:.3f}</b></span>'
            f'<span>Midpoint <b class="hbe-numeric">{mark:.3f}</b></span>'
            f'<span>High <b class="hbe-numeric">{high:.3f}</b></span></div>'
            f'<p class="hx-reading-note">Low bar {_stamp(low_at)} · High bar {_stamp(high_at)}.</p></figure>'
        )
    return "".join(result)


def _session_rows(snapshot: InstrumentIntelligence, ranges: Mapping, auction: Mapping) -> list[tuple]:
    evidence = snapshot.evidence["session_intelligence"]
    expected = EvidenceStatus.OBSERVED if ranges["mode"] == "live" else EvidenceStatus.MODELED
    if (evidence.status is not expected or evidence.observed_at != ranges["stamp"]
            or ranges["mode"] == "live" and evidence.provenance != snapshot.evidence["price_observation"].provenance):
        return []
    rows, raw = [], auction.get("sessions")
    runtime = {s.get("name"): s for s in raw if isinstance(s, Mapping)} if isinstance(raw, list) and len(raw) <= 3 else {}
    windows = _map(evidence.value).get("windows")
    if not isinstance(windows, tuple):
        return []
    for session in windows[:3]:
        s = _map(session)
        name, state = s.get("name"), s.get("state")
        opened, closed = _utc(s.get("opens_at")), _utc(s.get("ends_at"))
        if (name not in ("Asia", "London", "New York") or state not in ("completed", "developing", "upcoming")
                or not opened or not closed or not opened < closed):
            continue
        width = _number(s.get("range_usd_per_oz"))
        same = runtime.get(name, {})
        published = _number(same.get("addedRange")) if _utc(same.get("opensAt")) == opened and _utc(same.get("endsAt")) == closed else None
        rows.append((name, state.title(), _stamp(opened), _stamp(closed),
                     f"{width:.3f}" if width is not None else "Unavailable",
                     f"{published:.3f}" if published is not None else "Unavailable"))
    return rows


def _shadow_gauges(snapshot: InstrumentIntelligence, op: Mapping) -> list[tuple[str, str, str, str]]:
    """Only current published gauge evidence; strictly shadow, not score inputs."""
    shape = _map(op.get("shadow"))
    values = shape.get("gauges")
    if (snapshot.source_mode != "live" or not isinstance(values, list) or len(values) > 4):
        return []
    from zoneinfo import ZoneInfo

    today = snapshot.generated_at.astimezone(ZoneInfo("America/New_York")).date()
    rows = []
    for raw in values:
        match = _GAUGE.fullmatch(raw) if isinstance(raw, str) and len(raw) < 200 else None
        if not match:
            continue
        symbol, state, relation, when = match.groups()
        observed = _day(when)
        if observed is None or not 0 <= (today - observed).days <= 4:
            continue
        lag = sum((observed + timedelta(days=index)).weekday() < 5 for index in range(1, (today - observed).days + 1))
        if lag <= 1:
            rows.append((symbol, state, relation.title(), when))
    return rows


def _render_source_health(st, snapshot: InstrumentIntelligence, op: Mapping) -> None:
    if not op:
        return
    rows = []
    health = op.get("health")
    for raw in health[:8] if isinstance(health, list) else ():
        record = _map(raw)
        key, state, observed = record.get("key"), record.get("state"), record.get("observation")
        if not isinstance(key, str) or key not in _KNOWN_HEALTH:
            continue
        shown = _stamp(observed) if _utc(observed) else observed if _day(observed) else "Unavailable"
        rows.append((_KNOWN_HEALTH[key], shown,
                     _HEALTH_STATES.get(state, "Unreported") if isinstance(state, str) else "Unreported"))
    if rows:
        with st.expander("Source health · observation dates", expanded=False):
            st.caption(f"Statuses are as published at {_stamp(op.get('asOf'))}; publication time is not an observation time.")
            st.html(_table("Published source health", ("Source", "Observed", "Qualification"), rows))
    gauges = _shadow_gauges(snapshot, op)
    if gauges:
        st.html(_table("Silver context gauges · shadow only", ("Instrument", "Published state", "Relationship", "Date"), gauges))
        st.caption("Fresh shadow context only. These observations never modify production scoring.")


def render_auction(
    snapshot: InstrumentIntelligence, *, series: Iterable[CandleSeries] = (),
    runtime: Mapping | None = None, catalysts: Iterable = (),
) -> None:
    """Full source-aware auction tab, keeping raw offers separate from observations."""
    import streamlit as st

    st.subheader("Price & auction")
    supported = {f"{item.resolution} · {item.mode}": item for item in islice(series, 14)
                 if validate_series(snapshot, item)}
    if supported:
        label = st.selectbox("Candle resolution", tuple(supported), key=f"hbe-ohlc-{snapshot.instrument['id']}")
        selected = supported[label]
        disclosure = {
            "fixture": "Synthetic chart preview · not market data",
            "archive": "Private historical bid archive · not a live quote",
            "live": "Authorized provider observations · closed bars only",
        }[selected.mode]
        st.caption(f"{disclosure}. {selected.provider} · {selected.basis} · last close {_stamp(selected.candles[-1].closes_at)}.")
        st.plotly_chart(
            candle_figure(snapshot, selected, catalysts=catalysts), width="stretch",
            key=f"hbe-chart-{snapshot.instrument['id']}-{selected.mode}-{selected.resolution}",
            config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage", "lasso2d", "select2d"]},
        )
        st.caption("Only closed source bars are shown. Missing intervals are not filled. Candles do not reveal order-book liquidity.")
    elif snapshot.instrument["id"] == XAG:
        st.html('<p class="hbe-empty">No authorized raw OHLC series is connected. The live workbook publishes '
                'qualified range and midpoint observations, not bars. A midpoint or a score cannot be reconstructed as OHLC.</p>')
    else:
        st.html('<p class="hbe-empty">No authorized OHLC series is connected for this instrument. '
                'Model scores and published reference yields are not executable spot prices.</p>')

    op = _runtime_context(snapshot, runtime)
    ranges = _visible_ranges(snapshot)
    if ranges:
        st.html(_range_gauges(ranges))
        if ranges["basis"] == "UTC calendar windows":
            st.caption("UTC calendar windows are not broker session ranges. The published reading is an indicative midpoint.")
        if "weekly" not in ranges:
            st.caption("Weekly extremes are withheld when expected closed-bar coverage is incomplete.")
        auction = _runtime_fresh_auction(snapshot, op)
        baseline = _map(auction.get("dailyBaseline"))
        sample, consumed = baseline.get("sample"), _number(baseline.get("consumedPct"), maximum=100_000)
        if type(sample) is int and sample >= 15 and consumed is not None and _quote(baseline.get("median")) is not None:
            st.caption(f"Daily range is {consumed:.0f}% of the median of {sample} comparable completed sessions. "
                       "That is a historical comparison, not a remaining-expansion forecast.")
        rows = _session_rows(snapshot, ranges, auction)
        if rows:
            st.html(_table("Market-center windows · USD/oz", ("Window", "State", "Opens", "Ends", "Range", "Added range"), rows))
            st.caption("Market-center windows can overlap. They are not order-book observations.")
        prior = _prior_boundary(snapshot, ranges)
        if prior:
            state = {"above": "Two closed M5 bars above the prior high",
                     "below": "Two closed M5 bars below the prior low",
                     "not_confirmed": "Closed-bar acceptance not confirmed"}
            acceptance = prior["acceptance"]
            detail = state.get(acceptance, "Acceptance unavailable") if isinstance(acceptance, str) else "Acceptance unavailable"
            st.html(_table("Prior verified reference · price only", ("Window", "Low", "High", "Closed-bar evidence"), (
                (f"{prior['label']} · {prior['date']}", f"{prior['low']:.3f}", f"{prior['high']:.3f}", detail),
            )))
    elif snapshot.instrument["id"] == XAG:
        price = snapshot.evidence["price_observation"]
        reason = _h(price.reason) if price.reason and price.reason != "not_available_in_current_sources" else ""
        st.html('<p class="hbe-empty">No current qualified auction range for this snapshot.'
                + (f" {reason}" if reason else "") + "</p>")
    _render_source_health(st, snapshot, op)
