"""An opportunity review surface over existing readings, not a ranking model."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from math import isclose, isfinite
from urllib.parse import urlencode

from .contracts import EvidenceStatus, InstrumentIntelligence
from .registry import load_registry
from .workspace_auction import _runtime_context, _runtime_fresh_auction, summarize_auction
from .workspace_macro import InstrumentEvent, build_workspace_macro

MODES = (
    "All instruments",
    "Strong directional instruments",
    "Emerging directional changes",
    "Improving conviction",
    "Deteriorating conviction",
    "Material contradictions",
    "Cross-asset divergences",
    "Potential expansion environments",
    "Upcoming catalysts",
    "Recently changed instruments",
    "Owner priorities",
)
ORDERS = (
    "Published conviction",
    "Published confidence",
    "Regime age · youngest first",
    "Strength change · largest increase",
    "Strength change · largest decrease",
    "Nearest scheduled catalyst",
    "Latest score publication",
    "Instrument symbol",
)
_DIRECTIONAL = frozenset({"Bullish", "Bearish"})
_DIRECTIONS = _DIRECTIONAL | {"Neutral"}
_QUALITY = frozenset({"STRONG", "WEAK", "PROVISIONAL", "INSUFFICIENT EVIDENCE"})
_MAX_AGE = timedelta(hours=48)  # Same score publication window as the workbook projection.
_PEER_ALIGNMENT = "Published model alignment supports the thesis; not independent market confirmation."
_PEER_DIVERGENCE = "Published model alignment challenges the thesis; not independently observed."
_VERIFIED_WINDOW = frozenset({"covered", "coverage_ending"})
_HISTORY_FIELDS = (
    "As Of", "Instrument", "Direction", "Strength", "Confidence", "Evidence Status", "Prior Direction", "Prior Strength",
)


@dataclass(frozen=True)
class QualifiedPublication:
    at: datetime
    direction: str | None
    strength: float | None
    confidence: float | None
    quality: str | None
    prior_direction: str | None
    prior_strength: float | None


@dataclass(frozen=True)
class RadarRow:
    symbol: str
    name: str
    source_mode: str
    score_state: str
    published_at: datetime | None
    direction: str | None
    conviction: float | None
    confidence: float | None
    quality: str | None
    prior_direction: str | None
    prior_at: datetime | None
    direction_continuous: bool
    regime_age: int | None
    strength_change: float | None
    material_change: bool | None
    contradictions: tuple[str, ...]
    alignments: tuple[str, ...]
    divergences: tuple[str, ...]
    range_reading: str | None
    historical_expansion: tuple[str, ...]
    next_catalyst: InstrumentEvent | None
    calendar_state: str
    owner_priority: bool

    @property
    def qualified_score(self) -> bool:
        return (self.score_state == "published" and self.direction in _DIRECTIONS and self.conviction is not None
                and self.confidence is not None and self.confidence > 0 and self.quality != "INSUFFICIENT EVIDENCE")

    @property
    def direction_changed(self) -> bool:
        return (self.qualified_score and self.direction in _DIRECTIONAL
                and self.prior_direction in _DIRECTIONS and self.prior_direction != self.direction)


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (ValueError, OverflowError):
        return None
    return result if isfinite(result) and low <= result <= high else None


def _stamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value.astimezone(timezone.utc) if isinstance(value, datetime) and value.utcoffset() is not None else None


def _rows(value):
    if hasattr(value, "columns") and hasattr(value, "to_dict"):
        value = value[[name for name in _HISTORY_FIELDS if name in value.columns]].tail(50_000).to_dict(orient="records")
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes, Mapping)):
        from itertools import islice
        return (row for row in islice(value, 50_000) if isinstance(row, Mapping))
    return ()


def _read_publications(value, symbols):
    result = defaultdict(lambda: defaultdict(set))
    for row in _rows(value):
        symbol, at = row.get("Instrument"), _stamp(row.get("As Of"))
        if not isinstance(symbol, str) or symbol not in symbols or at is None:
            continue
        direction = row.get("Direction")
        quality = row.get("Evidence Status")
        prior = row.get("Prior Direction")
        result[symbol][at].add(QualifiedPublication(
            at,
            direction if isinstance(direction, str) and direction in _DIRECTIONS else None,
            _number(row.get("Strength"), 1, 10), _number(row.get("Confidence"), 0, 100),
            quality if isinstance(quality, str) and quality in _QUALITY else None,
            prior if isinstance(prior, str) and prior in _DIRECTIONS else None, _number(row.get("Prior Strength"), 1, 10),
        ))
    return result


def _current_value(item, field, published_at):
    evidence = item.evidence[field]
    return evidence.value if published_at is not None and evidence.status is EvidenceStatus.MODELED and (
        evidence.published_at == published_at
    ) else None


def _matched_publication(current, historical, stamp, direction, strength, confidence):
    if stamp is None or strength is None or confidence is None:
        return None
    # Conflicting current/history records at the same instant are not resolved by row order.
    candidates = current.get(stamp, set()) | historical.get(stamp, set())
    values = {(c.direction, c.strength, c.confidence, c.quality) for c in candidates}
    if len(values) != 1:
        return None
    check_direction, check_strength, check_confidence, _ = next(iter(values))
    if check_direction != direction or check_strength != strength or check_confidence != confidence:
        return None
    prior_fields = {(c.prior_direction, c.prior_strength) for c in candidates if c.prior_direction is not None}
    if len(prior_fields) > 1:
        return None
    return next(iter(candidates)) if not prior_fields else next(
        c for c in candidates if (c.prior_direction, c.prior_strength) in prior_fields
    )


def _prior_publication(historical, current, stamp):
    earlier = max((at for at in historical if at < stamp), default=None) if stamp is not None else None
    candidates = historical.get(earlier, set())
    if len(candidates) != 1:
        return None
    record = next(iter(candidates))
    if (record.direction is None or record.strength is None or record.confidence is None or record.confidence <= 0
            or record.quality in (None, "INSUFFICIENT EVIDENCE")):
        return None
    # The preceding archived row is not necessarily the model's immediately
    # preceding reading if the archive has gaps.
    if (current is None or current.prior_direction != record.direction or
            current.prior_strength != record.strength):
        return None
    return record


def _published_expansion(item, stamp, runtime):
    detail = []
    seasonal = item.evidence["seasonality"]
    watch = _mapping(seasonal.value)
    if (
        stamp is not None and seasonal.status is EvidenceStatus.HISTORICAL_DESCRIPTIVE
        and seasonal.published_at == stamp and watch.get("kind") == "volatility"
        and watch.get("watch") == "WATCH" and watch.get("limited_sample") is False
        and (n := _number(watch.get("sample_size"), 8, 20_000)) is not None and n.is_integer()
    ):
        detail.append(f"Published historical seasonal volatility watch · {n:g} annual observations; not a forecast.")
    auction = _runtime_fresh_auction(item, _runtime_context(item, runtime))
    baseline = _mapping(auction.get("dailyBaseline"))
    size = baseline.get("sample")
    median = _number(baseline.get("median"), .000001, 100_000)
    consumed = _number(baseline.get("consumedPct"), 0, 100_000)
    width = _number(_mapping(item.evidence["range_intelligence"].value).get("daily"), 0, 100_000)
    if (type(size) is int and size >= 15 and median is not None and consumed is not None and width is not None
            and isclose(consumed, width / median * 100, rel_tol=0, abs_tol=1)):
        detail.append(f"Developing range at {consumed:g}% of the published median of {size} comparable sessions; "
                      "not an expansion target.")
    return tuple(detail)


def _assess(item, *, universe, runtime, frames, history, publications, priorities):
    symbol = item.instrument["id"]
    score = item.evidence["directional_score"]
    stamp = score.published_at
    valid_cutoff = (item.source_mode in ("live", "fixture") and score.status is EvidenceStatus.MODELED
                    and stamp is not None and timedelta() <= item.generated_at - stamp <= _MAX_AGE)
    published = stamp if valid_cutoff else None
    shape = _mapping(score.value) if valid_cutoff else {}
    direction = _current_value(item, "direction", published)
    direction = direction if isinstance(direction, str) and direction in _DIRECTIONS else None
    conviction = _number(shape.get("signed_calibrated"), -10, 10)
    if conviction is not None and (
        direction is None or direction == "Bullish" and conviction <= 0 or direction == "Bearish" and conviction >= 0
        or direction == "Neutral" and conviction != 0
    ):
        conviction = None
    confidence = _number(_current_value(item, "confidence", published), 0, 100)
    strength = _number(shape.get("calibrated_strength"), 1, 10)
    source_quality = _matched_publication(publications, history, published, direction, strength, confidence)
    # A dated prior row must precede a matched present reading; a raw "Prior Direction" alone is insufficient.
    prior = _prior_publication(history, source_quality, published) if source_quality else None
    evidence_quality = source_quality.quality if source_quality else None
    regime = _number(_current_value(item, "regime_age", published), 1, 100_000)
    changes = _mapping(_current_value(item, "material_changes", published))
    delta = _number(changes.get("calibrated_strength_delta"), -9, 9)
    material = changes.get("material")
    model_supported = (conviction is not None and confidence is not None and confidence > 0
                       and evidence_quality != "INSUFFICIENT EVIDENCE")
    contradictions = _current_value(item, "material_contradictions", published)
    contradictions = tuple(dict.fromkeys(
        factor for fact in contradictions if isinstance(fact, Mapping)
        and isinstance((factor := fact.get("factor")), str) and 0 < len(factor) <= 50
    )) if isinstance(contradictions, (list, tuple)) else ()
    macro = build_workspace_macro(item, universe, runtime=runtime, frames=frames)
    # Calendar coverage notes are retained even when an event cannot enter the qualified filter.
    catalyst = min((
        event for event in macro.calendar if event.status == "scheduled" and event.at is not None
        and event.at >= item.generated_at and event.date <= macro.calendar_through
        and event.channel != "U.S. cash-market session"
    ), key=lambda event: event.at, default=None) if (
        macro.calendar_state in _VERIFIED_WINDOW and macro.calendar_through is not None
    ) else None
    state = ("published" if valid_cutoff else "stale"
             if score.status is EvidenceStatus.STALE or stamp is not None and item.generated_at - stamp > _MAX_AGE
             else "unavailable")
    return RadarRow(
        symbol, item.instrument["name"], item.source_mode, state, stamp, direction, conviction, confidence,
        evidence_quality, prior.direction if prior else None, prior.at if prior else None,
        source_quality is not None and direction in _DIRECTIONAL and source_quality.prior_direction == direction,
        int(regime) if regime is not None and regime.is_integer() else None,
        delta if model_supported and direction in _DIRECTIONAL else None,
        material if type(material) is bool and model_supported else None,
        contradictions if model_supported else (),
        tuple(row.instrument for row in macro.relations if row.thesis_read == _PEER_ALIGNMENT) if model_supported else (),
        tuple(row.instrument for row in macro.relations if row.thesis_read == _PEER_DIVERGENCE) if model_supported else (),
        summarize_auction(item), _published_expansion(item, published, runtime), catalyst, macro.calendar_state,
        symbol in priorities,
    )


def _filter(row, mode):
    if mode == "All instruments":
        return True
    if mode == "Strong directional instruments":
        return row.qualified_score and row.direction in _DIRECTIONAL and row.quality == "STRONG"
    if mode == "Emerging directional changes":
        return row.direction_changed
    if mode == "Improving conviction":
        return row.direction_continuous and row.strength_change is not None and row.strength_change > 0
    if mode == "Deteriorating conviction":
        return row.direction_continuous and row.strength_change is not None and row.strength_change < 0
    if mode == "Material contradictions":
        return bool(row.contradictions)
    if mode == "Cross-asset divergences":
        return bool(row.divergences)
    if mode == "Potential expansion environments":
        return any(value.startswith("Published historical seasonal volatility watch") for value in row.historical_expansion)
    if mode == "Upcoming catalysts":
        return row.next_catalyst is not None
    if mode == "Recently changed instruments":
        return row.material_change is True or row.direction_changed
    return row.owner_priority


def _ordered(row, order):
    if order == "Published conviction":
        value = -abs(row.conviction) if row.qualified_score else None
    elif order == "Published confidence":
        value = -row.confidence if row.qualified_score else None
    elif order == "Regime age · youngest first":
        value = row.regime_age
    elif order == "Strength change · largest increase":
        value = -row.strength_change if row.strength_change is not None else None
    elif order == "Strength change · largest decrease":
        value = row.strength_change
    elif order == "Nearest scheduled catalyst":
        value = row.next_catalyst.at if row.next_catalyst else None
    elif order == "Latest score publication":
        value = -row.published_at.timestamp() if row.published_at and row.score_state == "published" else None
    else:
        value = row.symbol
    return value is None, value


def discover_radar(
    snapshot: Mapping[str, InstrumentIntelligence], *, history=None, runtime=None, frames=None, priorities=(),
    mode=MODES[0], order=ORDERS[0],
) -> tuple[RadarRow, ...]:
    """Select and sort by one named dimension only; unknown values remain last."""
    if mode not in MODES or order not in ORDERS:
        raise ValueError("Unknown opportunity radar view.")
    definitions = load_registry()
    universe = {key: snapshot[key] for key in definitions if key in snapshot
                and isinstance(snapshot[key], InstrumentIntelligence) and snapshot[key].instrument["id"] == key}
    by_history = _read_publications(history, universe)
    by_scores = _read_publications(_mapping(frames).get("Instrument_Scores"), universe)
    favorites = set(priorities) & universe.keys()
    if "XAGUSD" in universe:
        favorites.add("XAGUSD")
    rows = (_assess(item, universe=universe, runtime=runtime, frames=frames,
                    history=by_history[symbol], publications=by_scores[symbol], priorities=favorites)
            for symbol, item in universe.items())
    # Stable ties retain canonical registry order. Owner focus cannot affect model ordering.
    return tuple(sorted((row for row in rows if _filter(row, mode)), key=lambda row: _ordered(row, order)))


def _instrument(row, instrument_href):
    path = (instrument_href(row.symbol) if instrument_href else
            "?" + urlencode({"view": "instrument", "instrument": row.symbol}))
    return (f'<a href="{escape(path, quote=True)}" aria-label="Open {escape(row.symbol)} workspace">'
            f"<strong>{escape(row.symbol)}</strong></a> · {escape(row.name)}")


def _value(value):
    from security_redaction import redact_text
    return escape(redact_text(str(value)), quote=True) if value is not None else '<span class="hbe-unavailable">Unavailable</span>'


def _datetime(value):
    return value.astimezone(timezone.utc).strftime("%d %b · %H:%M UTC") if value else None


def render_opportunity_radar(
    snapshot, *, history=None, runtime=None, frames=None, priorities=(), on_open=None, instrument_href=None,
) -> None:
    from streamlit import html, caption, selectbox, expander, button, columns, session_state
    from .terminal_views import _empty, _intro, _number_text, _table

    _intro("EVIDENCE REVIEW", "Opportunity Radar",
           "Find published changes and qualified context. Sort one dimension at a time; there is no opportunity score.")
    def preserve(widget):
        session_state[f"{widget}_preference"] = session_state[widget]

    for key, options in (("v6_radar_mode", MODES), ("v6_radar_order", ORDERS)):
        if key not in session_state:
            saved = session_state.get(f"{key}_preference")
            session_state[key] = saved if saved in options else options[0]
    left, right = columns(2)
    with left:
        mode = selectbox("Discovery mode", MODES, key="v6_radar_mode", on_change=preserve, args=("v6_radar_mode",))
    with right:
        order = selectbox("Sort by", ORDERS, key="v6_radar_order", on_change=preserve, args=("v6_radar_order",))
    rows = discover_radar(snapshot, history=history, runtime=runtime, frames=frames,
                          priorities=priorities, mode=mode, order=order)
    if not rows:
        _empty("No qualified rows for this mode",
               "Missing or stale evidence does not prove that a condition is absent. Try another discovery mode.")
    else:
        _table(
            "Opportunity review readings",
            ("Instrument", "Direction / conviction", "Confidence", "Regime age", "Strength Δ", "Review conditions", "Score publication"),
            ((_instrument(row, instrument_href),
              f'{_value(row.direction)} · {_number_text(row.conviction, signed=True, suffix="/10")}'
              if row.direction else _value(None),
              _value(f"{row.confidence:g}%" if row.confidence is not None else None),
              _value(f"{row.regime_age} trading days" if row.regime_age is not None else None),
              _number_text(row.strength_change, signed=True, suffix=" pts"),
              _value(" · ".join(labels) if (labels := _signals(row)) else None),
              _value(f"{row.score_state.capitalize()}: {_datetime(row.published_at)}" if row.published_at else None))
             for row in rows),
        )
        caption("Strength Δ compares calibrated strength magnitude, not price returns. "
                "A new direction and a strength change are separate observations. Stale values do not rank.")
        with expander("Range, historical expansion, confirmation and catalyst evidence"):
            _table(
                "Qualified discovery context",
                ("Instrument", "Closed-bar range", "Historical expansion context", "Pair-specific model confirmation",
                 "Published model divergence", "Next covered catalyst"),
                ((_instrument(row, instrument_href), _value(row.range_reading),
                  _value(" ".join(row.historical_expansion) or None),
                  _value(", ".join(row.alignments) or None), _value(", ".join(row.divergences) or None),
                  _value(f"{row.next_catalyst.label} · {row.next_catalyst.date:%d %b %Y} · "
                         f"{row.next_catalyst.clock_et}" if row.next_catalyst else
                         "No scheduled release in covered window" if row.calendar_state in _VERIFIED_WINDOW else
                         "Qualified schedule unavailable"))
                 for row in rows),
            )
            caption("Model relationships are neither causal claims nor independent observed confirmation.")
        if callable(on_open):
            instrument = selectbox("Open an instrument workspace", [row.symbol for row in rows], key="v6_radar_open")
            button("Open selected instrument", key="v6_radar_open_button", on_click=on_open, args=(instrument,))
    with expander("Opportunity asymmetry · research only"):
        html('<p class="hbe-context">These inputs are a research checklist. A developing range is not an expansion '
             'estimate; a historical retracement is not a risk limit. No opportunity ranking, expected return or '
             'risk–reward ratio is calculated.</p>')
        from .discovery_compare import _silver_trails

        candidates = (row for row in rows if row.qualified_score)
        _table("Asymmetry research inputs", ("Instrument", "Directional context", "Remaining expansion",
                                            "Historical retracement reference", "Contradiction", "Catalyst"),
               ((_instrument(row, instrument_href),
                 _value(", ".join(row.alignments) if row.alignments else "Qualified pair confirmation unavailable"),
                 _value("Not estimable · " + row.historical_expansion[0] if row.historical_expansion else None),
                 _value(_silver_trails(snapshot[row.symbol])),
                 _value(", ".join(row.contradictions) or "None flagged in the current model"),
                 _value(row.next_catalyst.label if row.next_catalyst else None)) for row in candidates))


def _signals(row):
    result = []
    if row.owner_priority:
        result.append("Owner priority")
    if row.quality == "STRONG" and row.qualified_score and row.direction in _DIRECTIONAL:
        result.append("Published strong evidence")
    if row.direction_changed:
        result.append(f"{row.prior_direction} → {row.direction} since {_datetime(row.prior_at)}")
    if row.material_change:
        result.append("Material change · published")
    if row.contradictions:
        result.append("Contradictions: " + ", ".join(row.contradictions))
    if row.divergences:
        result.append("Modeled divergence: " + ", ".join(row.divergences))
    if row.next_catalyst:
        result.append(f"Catalyst: {row.next_catalyst.label}")
    return tuple(result)
