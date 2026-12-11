"""Universe-wide, offline relationship research; never a source of production scores."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from functools import lru_cache
from hashlib import sha256
from math import expm1, fsum, isfinite, log, sqrt
from types import MappingProxyType

from .registry import load_registry


class Authority(str, Enum):
    ECONOMIC_CONTEXT = "economic_context"
    EMPIRICAL_RESEARCH = "empirical_research"
    SHADOW_RESEARCH = "shadow_research"
    VALIDATED_PRODUCTION_FACTOR = "validated_production_factor"


class SourceMode(str, Enum):
    HISTORICAL = "historical"
    SHADOW = "shadow"
    SYNTHETIC = "synthetic"


class Transform(str, Enum):
    LOG_RETURN = "price_log_return"
    YIELD_BP = "percent_yield_change_bps"


class RelationshipKind(str, Enum):
    MONETARY = "monetary"
    YIELD_DIFFERENTIAL = "yield_differential"
    COMMODITY = "commodity"
    INDUSTRIAL = "industrial"
    EQUITY = "equity"
    CURRENCY = "currency"
    POSITIONING = "positioning"
    VOLATILITY = "volatility"
    RELATIVE_STRENGTH = "relative_strength"
    RELEASE = "macroeconomic_release"


@dataclass(frozen=True, slots=True)
class RelationshipDefinition:
    instrument: str
    key: str
    kind: RelationshipKind
    authority: Authority
    interpretation: str
    source_refs: tuple[str, ...] = ()
    peer: str | None = None


_FUNDAMENTAL = {
    "real_yields": (RelationshipKind.MONETARY, ("FRED:DFII10",),
                    "Real yields frame the opportunity cost of holding monetary metals; response varies by regime."),
    "commercial_positioning": (RelationshipKind.POSITIONING, (),
                                "Use only registered CFTC futures proxies. They are not spot holdings or order flow."),
    "industrial_demand": (RelationshipKind.INDUSTRIAL, (),
                          "Industrial demand is an economic channel. No direct activity series is implied."),
    "volatility": (RelationshipKind.VOLATILITY, ("FRED:VIXCLS",),
                   "Broad U.S. equity volatility is market context, not the instrument's own implied volatility."),
    "treasury_yields": (RelationshipKind.MONETARY, (),
                        "U.S. Treasury yields frame one rates channel, without identifying causal contribution."),
}


@lru_cache(maxsize=1)
def relationship_definitions() -> Mapping[str, tuple[RelationshipDefinition, ...]]:
    """Definitions pinned to registry purposes, not to presumed available observations."""
    registry = load_registry()
    result = {}
    for instrument, item in registry.items():
        rows = []
        for role in item.fundamental_relationships:
            if role not in _FUNDAMENTAL:
                continue
            kind, refs, note = _FUNDAMENTAL[role]
            if role == "commercial_positioning":
                refs = tuple(f"{entry.provider}:{entry.symbol}" for entry in item.provider_symbols
                             if entry.purpose == "positioning_proxy")
            elif role == "treasury_yields":
                refs = tuple(dict.fromkeys(
                    f"{entry.provider}:{entry.symbol}"
                    for reference in (item, *(registry[peer] for peer in item.related_instruments))
                    for entry in reference.provider_symbols if entry.purpose == "reference_yield"
                ))
            rows.append(RelationshipDefinition(instrument, role, kind, Authority.ECONOMIC_CONTEXT, note, refs))
        if item.asset_class in ("fx", "fx-cross"):
            rows.append(RelationshipDefinition(
                instrument, "bilateral_rates", RelationshipKind.YIELD_DIFFERENTIAL, Authority.ECONOMIC_CONTEXT,
                "The two currency legs need separate same-tenor rate inputs. One country's yield is not a differential.",
            ))
        if item.asset_class == "metal":
            rows.append(RelationshipDefinition(
                instrument, "commodity_relative_context", RelationshipKind.COMMODITY, Authority.ECONOMIC_CONTEXT,
                "Metal and industrial-market comparisons need identified, non-interchangeable contracts or proxies.",
            ))
        rows.append(RelationshipDefinition(
            instrument, "official_release_window", RelationshipKind.RELEASE, Authority.ECONOMIC_CONTEXT,
            "Use only instrument-relevant, point-in-time official calendar records with publication timestamps.",
        ))
        for peer in item.related_instruments:
            peer_class = registry[peer].asset_class
            if peer_class.startswith("fx"):
                kind = RelationshipKind.CURRENCY
            elif peer_class == "equity":
                kind = RelationshipKind.EQUITY
            elif peer_class == "metal":
                kind = RelationshipKind.COMMODITY
            else:
                kind = RelationshipKind.YIELD_DIFFERENTIAL if item.asset_class == "rate" else RelationshipKind.MONETARY
            rows.append(RelationshipDefinition(
                instrument, f"peer:{peer}", kind, Authority.EMPIRICAL_RESEARCH,
                "Registered research peer; synchronized history and independent validation are required.", peer=peer,
            ))
            if peer_class == item.asset_class and (peer_class == "rate" or
                                                   (item.quote_currency and item.quote_currency == registry[peer].quote_currency)):
                rows.append(RelationshipDefinition(
                    instrument, f"relative:{peer}", RelationshipKind.RELATIVE_STRENGTH, Authority.EMPIRICAL_RESEARCH,
                    "Compare equivalent return bases or yield changes only; matching a registry quote is not a data check.",
                    peer=peer,
                ))
        result[instrument] = tuple(rows)
    return MappingProxyType(result)


def _utc(stamp: datetime) -> datetime:
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError("A timezone-aware observation and availability timestamp are required.")
    return stamp.astimezone(timezone.utc)


def _number(value) -> bool:
    return type(value) in (int, float) and abs(value) < 1e30 and isfinite(value)


@dataclass(frozen=True, slots=True)
class MarketInterval:
    """A closed observation interval with a separately known earliest availability."""

    start: datetime
    end: datetime
    known_at: datetime
    start_value: float
    end_value: float

    def __post_init__(self):
        start, end, known = map(_utc, (self.start, self.end, self.known_at))
        if not start < end <= known:
            raise ValueError("Require interval start, end and publication in chronological order.")
        if not (_number(self.start_value) and _number(self.end_value)):
            raise ValueError("Interval endpoints must be finite numerical observations.")
        for key, value in (("start", start), ("end", end), ("known_at", known)):
            object.__setattr__(self, key, value)


@dataclass(frozen=True, slots=True)
class MarketSeries:
    instrument: str
    transform: Transform
    intervals: tuple[MarketInterval, ...]
    source: str
    authorized: bool = False
    mode: SourceMode = SourceMode.HISTORICAL
    comparable: str | None = None

    def __post_init__(self):
        registry = load_registry()
        if self.instrument not in registry:
            raise ValueError("A canonical instrument identity is required; provider aliases are not interchangeable.")
        if not isinstance(self.transform, Transform) or not isinstance(self.mode, SourceMode):
            raise ValueError("An explicit transform and source mode are required.")
        if (registry[self.instrument].asset_class == "rate") != (self.transform is Transform.YIELD_BP):
            raise ValueError("Reference yields must be expressed as percentage-point readings, not price levels.")
        if type(self.authorized) is not bool or not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("An explicit authorization state and source identity are required.")
        if self.comparable is not None and (not isinstance(self.comparable, str) or not self.comparable.strip()
                                            or len(self.comparable) > 96):
            raise ValueError("A bounded, explicit comparable return basis is required.")
        spans = tuple(self.intervals)
        if len(spans) > 60_000 or not all(isinstance(bar, MarketInterval) for bar in spans):
            raise ValueError("Relationship studies require a bounded sequence of typed intervals.")
        if any(old.end > new.start for old, new in zip(spans, spans[1:])):
            raise ValueError("Intervals must be sorted, non-overlapping and unique.")
        if self.transform is Transform.LOG_RETURN and any(
            min(bar.start_value, bar.end_value) <= 0 for bar in spans
        ):
            raise ValueError("Log-return intervals require positive prices.")
        if self.transform is Transform.YIELD_BP and any(max(abs(bar.start_value), abs(bar.end_value)) > 50 for bar in spans):
            raise ValueError("The reference yield endpoint is outside the supported percent-yield convention.")
        object.__setattr__(self, "intervals", spans)


@dataclass(frozen=True, slots=True)
class RegimeTag:
    instrument: str
    interval_start: datetime
    known_at: datetime
    label: str

    def __post_init__(self):
        if self.instrument not in load_registry():
            raise ValueError("A canonical regime instrument is required.")
        start, known = _utc(self.interval_start), _utc(self.known_at)
        if not isinstance(self.label, str) or not self.label.strip() or len(self.label) > 72 or not self.label.isprintable():
            raise ValueError("A bounded plain-text regime identity is required.")
        object.__setattr__(self, "interval_start", start)
        object.__setattr__(self, "known_at", known)


@dataclass(frozen=True, slots=True)
class PairResearchSpec:
    holdout_start: datetime
    as_of: datetime
    lags: tuple[int, ...] = (-2, -1, 0, 1, 2)
    rolling_size: int = 30
    min_train: int = 40
    min_holdout: int = 30
    min_abs_correlation: float = 0.25
    alpha: float = 0.05

    def __post_init__(self):
        start, as_of = _utc(self.holdout_start), _utc(self.as_of)
        if start >= as_of:
            raise ValueError("Holdout must begin strictly before the study cutoff.")
        lags = tuple(self.lags)
        if (not lags or len(lags) > 11 or len(set(lags)) != len(lags)
                or any(type(k) is not int or not -5 <= k <= 5 for k in lags)):
            raise ValueError("Predeclare distinct integer leads/lags from -5 to +5 matched intervals.")
        if any(type(n) is not int or not 8 <= n <= 5000 for n in (self.rolling_size, self.min_train, self.min_holdout)):
            raise ValueError("Research window lengths must be explicit, bounded and not fewer than eight intervals.")
        if (not _number(self.alpha) or not _number(self.min_abs_correlation)
                or not 0 < self.alpha < 1 or not 0 < self.min_abs_correlation < 1):
            raise ValueError("Use bounded research thresholds, fixed independently of the holdout.")
        object.__setattr__(self, "holdout_start", start)
        object.__setattr__(self, "as_of", as_of)
        object.__setattr__(self, "lags", lags)


@dataclass(frozen=True, slots=True)
class Association:
    """Agreement excludes flats; relative change covers matched intervals only."""

    n: int
    correlation: float | None
    nonflat: int
    agreement: float | None
    divergence: float | None
    relative_change: float | None = None
    relative_unit: str | None = None


@dataclass(frozen=True, slots=True)
class RollingAssociation:
    interval_end: datetime
    known_at: datetime
    n: int
    correlation: float | None


@dataclass(frozen=True, slots=True)
class DirectionBaseline:
    n: int
    research_accuracy: float
    train_majority_accuracy: float
    excess_accuracy: float


@dataclass(frozen=True, slots=True)
class LagFinding:
    matched_intervals: int
    training: Association
    holdout: Association
    diagnostic_p: float | None
    family_adjusted_diagnostic: float | None
    null_shifts: int
    evaluation: str
    direction_baseline: DirectionBaseline | None


@dataclass(frozen=True, slots=True)
class RegimeFinding:
    label: str
    training: Association
    holdout: Association


@dataclass(frozen=True, slots=True)
class PairStudy:
    left: str
    right: str
    mode: SourceMode | None
    status: str
    reason: str | None
    train: Association
    holdout: Association
    relationship_stability: str
    rolling: tuple[RollingAssociation, ...]
    lag_finding: LagFinding | None
    regimes: tuple[RegimeFinding, ...]
    family_size: int
    plan_key: str
    authority: Authority
    policy: str = "Research only. No causal inference, trade signal or production-factor authorization."


@dataclass(frozen=True, slots=True)
class _Aligned:
    left_interval: MarketInterval
    right_interval: MarketInterval
    left: float
    right: float

    @property
    def start(self):
        return self.left_interval.start

    @property
    def end(self):
        return self.left_interval.end

    @property
    def known_at(self):
        return max(self.left_interval.known_at, self.right_interval.known_at)


def _changes(bar: MarketInterval, transform: Transform) -> float:
    if transform is Transform.YIELD_BP:
        return (bar.end_value - bar.start_value) * 100
    return log(bar.end_value) - log(bar.start_value)


def _aligned(left, right, as_of):
    right_by_interval = {(v.start, v.end): v for v in right.intervals if v.known_at <= as_of}
    result = []
    for a in left.intervals:
        b = right_by_interval.get((a.start, a.end))
        if b is None or a.known_at > as_of:
            continue
        result.append(_Aligned(a, b, _changes(a, left.transform), _changes(b, right.transform)))
    return tuple(result)


def _correlation(values):
    if len(values) < 3:
        return None
    n = len(values)
    mean_a = fsum(a for a, _ in values) / n
    mean_b = fsum(b for _, b in values) / n
    sd_a = fsum((a - mean_a) ** 2 for a, _ in values)
    sd_b = fsum((b - mean_b) ** 2 for _, b in values)
    if sd_a == 0 or sd_b == 0:
        return None
    covariance = fsum((a - mean_a) * (b - mean_b) for a, b in values)
    return max(-1.0, min(1.0, covariance / sqrt(sd_a * sd_b)))


def _association(values, relative=None):
    pairs = [(a, b) for a, b in values if a and b]
    agree = sum((a > 0) == (b > 0) for a, b in pairs)
    relative_value = None
    if values and relative:
        total = fsum(a - b for a, b in values)
        if relative == "bps":
            relative_value = total
        elif abs(total) < 650:
            relative_value = 100 * expm1(total)
    return Association(len(values), _correlation(values), len(pairs),
                       agree / len(pairs) if pairs else None, (len(pairs) - agree) / len(pairs) if pairs else None,
                       relative_value, relative if relative_value is not None else None)


def _relative_type(left, right):
    if left.transform is right.transform is Transform.YIELD_BP:
        return "bps"
    if left.transform is right.transform is Transform.LOG_RETURN and left.comparable and left.comparable == right.comparable:
        return "relative_return_pct"
    return None


def _returns(rows):
    return tuple((row.left, row.right) for row in rows)


def _lagged(rows, lag):
    distance = abs(lag)
    if not lag:
        return _returns(rows)
    result = []
    for i in range(len(rows) - distance):
        a, b = rows[i], rows[i + distance]
        if any(rows[k].end != rows[k + 1].start for k in range(i, i + distance)):
            continue  # Never close over absent matched intervals, weekends or different session gaps.
        if lag > 0 and a.left_interval.known_at <= b.start:
            result.append((a.left, b.right))
        elif lag < 0 and a.right_interval.known_at <= b.start:
            result.append((b.left, a.right))
    return tuple(result)


def _circular_diagnostic(values, observed):
    """An exploratory stationary-series null; cyclic shifts preserve within-series order."""
    if observed is None or len(values) < 8:
        return None, 0
    n = len(values)
    mean_a = fsum(a for a, _ in values) / n
    mean_b = fsum(b for _, b in values) / n
    left, right = tuple(a - mean_a for a, _ in values), tuple(b - mean_b for _, b in values)
    scale = sqrt(fsum(a * a for a in left) * fsum(b * b for b in right))
    if not scale:
        return None, 0
    # A fixed grid, independent of the observations; no hyperparameter search.
    count = min(1023, n - 1)
    shifts = ((i * (n - 1)) // count for i in range(1, count + 1))
    exceeded = 0
    for k in shifts:
        correlation = fsum(a * b for a, b in zip(left, right[k:] + right[:k])) / scale
        exceeded += abs(correlation) + 1e-12 >= abs(observed)
    return (exceeded + 1) / (count + 1), count


def _direction_baseline(training, holdout, lag, sign):
    if lag == 0:
        return None
    t = tuple((a, b) if lag > 0 else (b, a) for a, b in training)
    v = tuple(((a, b) if lag > 0 else (b, a)) for a, b in holdout if a and b)
    known = [b for _, b in t if b]
    if not v or not known:
        return None
    votes = sum((b > 0) - (b < 0) for b in known)
    if not votes:
        return None  # No majority was available to lock from training.
    positive = votes > 0
    hits = sum(((a > 0) == sign) == (b > 0) for a, b in v)
    baseline = sum((b > 0) == positive for _, b in v)
    n = len(v)
    return DirectionBaseline(n, hits / n, baseline / n, (hits - baseline) / n)


def _lead_lag(train, holdout, spec, family_size, mode):
    candidates = []
    for lag in spec.lags:
        observations = _lagged(train, lag)
        stats = _association(observations)
        if stats.n >= spec.min_train and stats.correlation is not None:
            candidates.append((lag, observations, stats))
    if not candidates:
        return None
    # Holdout is never used to select a lag or the training direction.
    lag, selected, formation = max(candidates, key=lambda c: (abs(c[2].correlation), -abs(c[0]), c[0]))
    validation_values = _lagged(holdout, lag)
    validation = _association(validation_values)
    if validation.n < spec.min_holdout or validation.correlation is None:
        return LagFinding(lag, formation, validation, None, None, 0, "insufficient_holdout", None)
    p, shifts = _circular_diagnostic(validation_values, validation.correlation)
    adjusted = min(1.0, p * family_size) if p is not None else None
    signs_agree = (formation.correlation > 0) == (validation.correlation > 0)
    baseline = _direction_baseline(selected, validation_values, lag, formation.correlation > 0)
    if mode is not SourceMode.HISTORICAL:
        outcome = f"{mode.value}_only"
    elif min(abs(formation.correlation), abs(validation.correlation)) < spec.min_abs_correlation or not signs_agree:
        outcome = "not_replicated"
    elif (shifts + 1) * spec.alpha < family_size:
        outcome = "insufficient_test_resolution"
    elif adjusted is None or adjusted > spec.alpha:
        outcome = "not_replicated"
    elif lag and baseline is None:
        outcome = "baseline_unavailable"
    elif baseline is not None and baseline.excess_accuracy <= 0:
        outcome = "no_directional_increment"
    else:
        outcome = "holdout_supported_research"
    return LagFinding(lag, formation, validation, p, adjusted, shifts, outcome, baseline)


def _rolling(rows, size):
    # Retain a bounded tail for display; apply publication independence per rolling window.
    for i in range(max(size, len(rows) - 250 + 1), len(rows) + 1):
        window = rows[i-size:i]
        yield RollingAssociation(window[-1].end, max(row.known_at for row in window),
                                 len(window), _correlation(_returns(window)))


def _stability(train, holdout, spec):
    if (train.n < spec.min_train or holdout.n < spec.min_holdout or train.correlation is None
            or holdout.correlation is None):
        return "insufficient_history"
    if min(abs(train.correlation), abs(holdout.correlation)) < spec.min_abs_correlation:
        return "weak_or_inconclusive"
    if (train.correlation > 0) != (holdout.correlation > 0):
        return "sign_reversal"
    return "descriptively_consistent_positive" if train.correlation > 0 else "descriptively_consistent_negative"


def _regimes(train, holdout, tags, lead, spec):
    votes = [_returns(train), _returns(holdout)]
    grouped = defaultdict(lambda: [[], []])
    for index, side in enumerate((train, holdout)):
        for row, values in zip(side, votes[index]):
            label = tags.get((lead, row.start))
            if label:
                grouped[label][index].append(values)
    return tuple(RegimeFinding(name, _association(samples[0]), _association(samples[1]))
                 for name, samples in sorted(grouped.items())
                 if len(samples[0]) >= spec.min_train and len(samples[1]) >= spec.min_holdout)


def evaluate_relationships(
    series: Mapping[str, MarketSeries], pairs: Iterable[tuple[str, str]], spec: PairResearchSpec,
    *, regimes: Iterable[RegimeTag] = (),
) -> tuple[PairStudy, ...]:
    """Fixed experiment, chronological cohorts and comparable, jointly known observations.

    The holdout diagnostic is a stationary-series circular-shift screen, not a
    claim of exogeneity, causal significance or independent execution efficacy.
    A precommitted family includes *all* nominated pairs and lags (even if data
    are unavailable). Keep the plan key and do not retune against this holdout.
    """
    registry = load_registry()
    ordered = tuple(tuple(pair) for pair in pairs)
    if len(ordered) > 100 or any(len(pair) != 2 or pair[0] == pair[1] or any(sym not in registry for sym in pair)
                                 for pair in ordered):
        raise ValueError("Predeclare a bounded family of distinct canonical instrument pairs.")
    if len(set(frozenset(pair) for pair in ordered)) != len(ordered):
        raise ValueError("Do not count reversed duplicates as independent pair hypotheses.")
    plan_key = sha256(repr((ordered, spec)).encode("utf-8")).hexdigest()[:16]
    family_size = len(ordered) * len(spec.lags)
    available_tags = defaultdict(set)
    for tag in regimes:
        if not isinstance(tag, RegimeTag):
            raise ValueError("Regime research requires typed point-in-time tags.")
        if tag.known_at <= tag.interval_start <= spec.as_of:
            available_tags[tag.instrument, tag.interval_start].add(tag.label)
    tags = {key: next(iter(v)) for key, v in available_tags.items() if len(v) == 1}
    empty = _association(())
    result = []
    for a, b in ordered:
        left, right = series.get(a), series.get(b)
        mode = left.mode if isinstance(left, MarketSeries) and isinstance(right, MarketSeries) and left.mode is right.mode else None
        authority = Authority.SHADOW_RESEARCH if mode is SourceMode.SHADOW else Authority.EMPIRICAL_RESEARCH
        reason = None
        if not isinstance(left, MarketSeries) or not isinstance(right, MarketSeries):
            reason = "One or both qualified series are missing."
        elif left.instrument != a or right.instrument != b or not (left.authorized and right.authorized):
            reason = "One or both series are unauthorized or mapped to a different canonical identity."
        elif mode is None:
            reason = "Different source modes cannot be blended."
        if reason:
            result.append(PairStudy(a, b, mode, "unavailable", reason, empty, empty, "insufficient_history", (),
                                    None, (), family_size, plan_key, authority))
            continue
        aligned = _aligned(left, right, spec.as_of)
        train = tuple(row for row in aligned if row.known_at < spec.holdout_start)
        holdout = tuple(row for row in aligned if row.start >= spec.holdout_start)
        relative_type = _relative_type(left, right)
        train_stats, validation_stats = _association(_returns(train), relative_type), _association(_returns(holdout), relative_type)
        if min(train_stats.n, validation_stats.n) == 0:
            reason = "No jointly available exact-interval overlap in one or both chronological cohorts."
        if train_stats.n < spec.min_train or validation_stats.n < spec.min_holdout:
            status = "insufficient_history"
            reason = reason or "The predeclared minimum comparable intervals was not met in both cohorts."
        elif train_stats.correlation is None or validation_stats.correlation is None:
            status = "insufficient_variation"
            reason = "One or both paired cohorts have no measurable return variation."
        else:
            status = "research_only" if mode is SourceMode.HISTORICAL else f"{mode.value}_only"
        result.append(PairStudy(
            a, b, mode, status, reason, train_stats, validation_stats, _stability(train_stats, validation_stats, spec),
            tuple(_rolling(aligned, spec.rolling_size)), _lead_lag(train, holdout, spec, family_size, mode),
            _regimes(train, holdout, tags, a, spec), family_size, plan_key, authority,
        ))
    return tuple(result)


def relationship_summary(study: PairStudy) -> str:
    """Operator-language evidence, without directing trades or changing conviction."""
    prefix = f"{study.left} / {study.right}"
    if study.mode is SourceMode.SYNTHETIC:
        return f"{prefix}: synthetic research fixture only."
    if study.mode is SourceMode.SHADOW:
        return f"{prefix}: shadow research only; no production factor or confirmation was established."
    if study.status in ("unavailable", "insufficient_history"):
        return f"{prefix}: insufficient comparable point-in-time history; no relationship is asserted."
    if study.status == "insufficient_variation":
        return f"{prefix}: insufficient paired return variation; no relationship is asserted."
    candidate = study.lag_finding
    if candidate and candidate.evaluation == "holdout_supported_research":
        if candidate.matched_intervals == 0:
            return f"{prefix}: their returns showed a same-interval association in a historical holdout, not causation."
        lead, follows = ((study.left, study.right) if candidate.matched_intervals > 0 else (study.right, study.left))
        lag = abs(candidate.matched_intervals)
        return f"{lead} historically preceded {follows} by {lag} matched interval(s) in a holdout. Research only."
    if study.relationship_stability == "sign_reversal":
        return f"{prefix}: the return relationship changed sign across chronological samples; not stable confirmation."
    return f"{prefix}: historical co-movement is descriptive; no separately qualified lead was established."
