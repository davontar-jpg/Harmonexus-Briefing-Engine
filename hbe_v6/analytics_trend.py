"""Point-in-time trend research on authorized, instrument-specific OHLC.

Inputs are supplied by an operator or adapter: this module has no data access,
clock, scoring, operational stop output, or provider-specific assumptions.
"""
from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from heapq import heappop, heappush
from math import comb, isfinite
from statistics import mean, median
from zoneinfo import ZoneInfo


class Horizon(str, Enum):
    DAILY = "daily"
    MULTI_DAY = "multi_day"
    CALENDAR_WEEK = "calendar_week"
    ROLLING_WEEK = "rolling_week"
    MONTHLY = "monthly"


class Direction(str, Enum):
    BULLISH = "bullish"
    BEARISH = "bearish"

    @property
    def sign(self) -> int:
        return 1 if self is Direction.BULLISH else -1


class Cohort(str, Enum):
    DESCRIPTIVE = "historical_descriptive"
    ENTRY_KNOWN = "observable_at_entry_replay"


class Outcome(str, Enum):
    HEALTHY = "healthy"
    DETERIORATING = "deteriorating"
    UNRESOLVED = "unresolved"


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required.")
    return value.astimezone(timezone.utc)


def _number(value, *, minimum: float | None = None) -> bool:
    try:
        return (type(value) in (int, float) and isfinite(value)
                and (minimum is None or value >= minimum))
    except OverflowError:
        return False


@dataclass(frozen=True)
class SessionWindow:
    opens_at: datetime
    closes_at: datetime

    def __post_init__(self):
        object.__setattr__(self, "opens_at", _utc(self.opens_at))
        object.__setattr__(self, "closes_at", _utc(self.closes_at))
        if self.opens_at >= self.closes_at:
            raise ValueError("A trading window must close after its open.")


@dataclass(frozen=True)
class TrendSession:
    day: date
    windows: tuple[SessionWindow, ...]

    def __post_init__(self):
        object.__setattr__(self, "windows", tuple(self.windows))
        if type(self.day) is not date or not self.windows:
            raise ValueError("An explicit dated session with trading windows is required.")
        if any(a.closes_at > b.opens_at for a, b in zip(self.windows, self.windows[1:])):
            raise ValueError("Session trading windows must be ordered and non-overlapping.")


@dataclass(frozen=True)
class TrendMarket:
    instrument: str
    series: str
    unit: str
    calendar: str
    timezone_name: str
    coverage_start: date
    coverage_end: date
    interval: timedelta
    sessions: tuple[TrendSession, ...]
    historical_use_authorized: bool = False
    positive_quotes: bool = True
    closed_days: frozenset[date] = frozenset()
    week_start: int = 0

    def __post_init__(self):
        object.__setattr__(self, "sessions", tuple(self.sessions))
        object.__setattr__(self, "closed_days", frozenset(self.closed_days))
        if not all(isinstance(x, str) and bool(x.strip()) for x in
                   (self.instrument, self.series, self.unit, self.calendar, self.timezone_name)):
            raise ValueError("Instrument, series, unit, calendar and timezone are required.")
        ZoneInfo(self.timezone_name)
        if (type(self.coverage_start) is not date or type(self.coverage_end) is not date
                or self.coverage_start > self.coverage_end or not self.sessions
                or (self.coverage_end - self.coverage_start).days > 366 * 50
                or type(self.week_start) is not int or not 0 <= self.week_start <= 6
                or not isinstance(self.interval, timedelta) or not timedelta(0) < self.interval <= timedelta(hours=24)):
            raise ValueError("Explicit calendar coverage and a valid OHLC interval are required.")
        open_days = {session.day for session in self.sessions}
        if (any(type(day) is not date or not self.coverage_start <= day <= self.coverage_end for day in self.closed_days)
                or open_days & self.closed_days
                or len(open_days | self.closed_days) != (self.coverage_end - self.coverage_start).days + 1):
            raise ValueError("Every covered venue date must be marked open or explicitly closed.")
        for session in self.sessions:
            if not self.coverage_start <= session.day <= self.coverage_end:
                raise ValueError("Trading date lies outside declared calendar coverage.")
            if any((w.closes_at - w.opens_at) % self.interval for w in session.windows):
                raise ValueError("Each supplied trading window must be tiled by the source interval.")
        for a, b in zip(self.sessions, self.sessions[1:]):
            if a.day >= b.day or a.windows[-1].closes_at > b.windows[0].opens_at:
                raise ValueError("Trading sessions must be ordered, distinct and non-overlapping.")

    @property
    def identity(self):
        return self.instrument, self.series, self.unit


@dataclass(frozen=True)
class TrendBar:
    instrument: str
    series: str
    unit: str
    opens_at: datetime
    closes_at: datetime
    known_at: datetime
    open: float
    high: float
    low: float
    close: float

    def __post_init__(self):
        for name in ("opens_at", "closes_at", "known_at"):
            object.__setattr__(self, name, _utc(getattr(self, name)))
        if (not self.opens_at < self.closes_at <= self.known_at
                or not all(_number(v) for v in (self.open, self.high, self.low, self.close))
                or not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high):
            raise ValueError("Invalid or unpublished OHLC bar.")


@dataclass(frozen=True)
class Setup:
    entry_at: datetime
    direction: Direction | None = None
    known_at: datetime | None = None

    def __post_init__(self):
        object.__setattr__(self, "entry_at", _utc(self.entry_at))
        if self.known_at is not None:
            object.__setattr__(self, "known_at", _utc(self.known_at))
        if self.direction is None and self.known_at is None:
            return  # descriptive direction may only be assigned after observing the outcome
        if not isinstance(self.direction, Direction) or self.known_at is None or self.known_at > self.entry_at:
            raise ValueError("A replay direction must be timestamped no later than the entry.")


@dataclass(frozen=True)
class TrendSample:
    market: TrendMarket
    horizon: Horizon
    setup: Setup
    direction: Direction
    cohort: Cohort
    bars: tuple[TrendBar, ...]

    def __post_init__(self):
        object.__setattr__(self, "bars", tuple(self.bars))
        if (self.market.historical_use_authorized is not True or not self.bars
                or self.bars[0].opens_at != self.setup.entry_at or not isinstance(self.direction, Direction)
                or not isinstance(self.horizon, Horizon) or not isinstance(self.cohort, Cohort)
                or self.cohort is Cohort.ENTRY_KNOWN and self.setup.direction is not self.direction
                or self.cohort is Cohort.DESCRIPTIVE and self.setup.direction is not None
                or any((bar.instrument, bar.series, bar.unit) != self.market.identity or
                       bar.closes_at - bar.opens_at != self.market.interval or
                       self.market.positive_quotes and bar.low <= 0 for bar in self.bars)
                or any(a.closes_at > b.opens_at for a, b in zip(self.bars, self.bars[1:]))):
            raise ValueError("Unqualified trend sample or incompatible series metadata.")

    @property
    def start(self) -> datetime:
        return self.setup.entry_at

    @property
    def end(self) -> datetime:
        return self.bars[-1].closes_at

    @property
    def available_at(self) -> datetime:
        return max(bar.known_at for bar in self.bars)


def _sessions(market: TrendMarket, start: int, horizon: Horizon, multi_day: int, rolling_week: int):
    if horizon in (Horizon.DAILY, Horizon.MULTI_DAY, Horizon.ROLLING_WEEK):
        size = {Horizon.DAILY: 1, Horizon.MULTI_DAY: multi_day, Horizon.ROLLING_WEEK: rolling_week}[horizon]
        subset = market.sessions[start : start + size]
        return subset if len(subset) == size else ()
    day = market.sessions[start].day
    if horizon is Horizon.CALENDAR_WEEK:
        floor = day - timedelta(days=(day.weekday() - market.week_start) % 7)
        ceiling = floor + timedelta(days=6)
    else:
        floor = day.replace(day=1)
        ceiling = day.replace(day=monthrange(day.year, day.month)[1])
    if not market.coverage_start <= floor <= ceiling <= market.coverage_end:
        return ()
    return tuple(session for session in market.sessions[start:] if session.day <= ceiling)


def build_trend_sample(market: TrendMarket, bars: Iterable[TrendBar], setup: Setup, horizon: Horizon,
                       *, as_of: datetime, multi_day_sessions: int = 3, rolling_week_sessions: int = 5) -> TrendSample | None:
    """Build one complete post-entry path from declared, not inferred, sessions.

    The input calendar must authoritatively enumerate the entire covered label
    range (including explicit closed dates). No weekday arithmetic invents
    a session. A missing expected source bar withholds the sample.
    """
    cutoff = _utc(as_of)
    if not isinstance(horizon, Horizon):
        raise ValueError("An explicit holding horizon is required.")
    if any(type(n) is not int or not 2 <= n <= 30 for n in (multi_day_sessions, rolling_week_sessions)):
        raise ValueError("Session horizon lengths must be whole numbers between 2 and 30.")
    if market.historical_use_authorized is not True or setup.entry_at > cutoff:
        return None
    anchor = next((index for index, session in enumerate(market.sessions)
                   if any(w.opens_at <= setup.entry_at < w.closes_at and
                          not ((setup.entry_at - w.opens_at) % market.interval) for w in session.windows)), None)
    if anchor is None:
        return None
    sessions = _sessions(market, anchor, horizon, multi_day_sessions, rolling_week_sessions)
    if not sessions or sessions[-1].windows[-1].closes_at > cutoff:
        return None
    starts = []
    for session in sessions:
        for window in session.windows:
            cursor = max(window.opens_at, setup.entry_at)
            while cursor < window.closes_at:
                starts.append(cursor)
                cursor += market.interval
    expected = set(starts)
    by_start = {}
    for bar in bars:
        if bar.opens_at not in expected:
            continue
        if (bar.opens_at in by_start or (bar.instrument, bar.series, bar.unit) != market.identity
                or bar.closes_at - bar.opens_at != market.interval or bar.known_at > cutoff
                or market.positive_quotes and bar.low <= 0):
            return None
        by_start[bar.opens_at] = bar
    if by_start.keys() != expected:
        return None
    path = tuple(by_start[start] for start in starts)
    if setup.direction is not None:
        return TrendSample(market, horizon, setup, setup.direction, Cohort.ENTRY_KNOWN, path)
    move = path[-1].close - path[0].open
    if move == 0:
        return None
    direction = Direction.BULLISH if move > 0 else Direction.BEARISH
    return TrendSample(market, horizon, setup, direction, Cohort.DESCRIPTIVE, path)


@dataclass(frozen=True)
class OutcomeRule:
    """Instrument-specific thresholds in raw quote units, never a direction rule."""

    favorable_close: float
    retained_fraction: float
    adverse_close: float

    def __post_init__(self):
        if not (_number(self.favorable_close, minimum=0) and self.favorable_close > 0
                and _number(self.adverse_close, minimum=0) and self.adverse_close > 0
                and _number(self.retained_fraction, minimum=0) and self.retained_fraction <= 1):
            raise ValueError("Positive outcome thresholds and a retention fraction are required.")


@dataclass(frozen=True)
class Recovery:
    depth: float
    market_minutes_to_recover: float


@dataclass(frozen=True)
class PathMeasure:
    cohort: Cohort
    unit: str
    favorable_excursion: float
    adverse_excursion: float
    recovered_retracements: tuple[Recovery, ...]
    largest_nonterminal_retracement: float | None
    terminal_retracement: float
    close_excursion: float
    max_close_drawdown: float
    outcome: Outcome


def measure_path(sample: TrendSample, rule: OutcomeRule) -> PathMeasure:
    """Treat high/low as excursion bounds; recoveries use observed closes only."""
    side, anchor = sample.direction.sign, sample.bars[0].open
    mfe = mae = peak = valley = drawdown = value = 0.0
    valley_index = None
    recovered = []
    for index, bar in enumerate(sample.bars):
        good, bad = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        mfe = max(mfe, side * (good - anchor))
        mae = max(mae, -side * (bad - anchor))
        value = side * (bar.close - anchor)
        drawdown = max(drawdown, peak - value)
        if value > peak:
            if valley_index is not None:
                elapsed = (index - valley_index) * sample.market.interval.total_seconds() / 60
                recovered.append(Recovery(peak - valley, elapsed))
            peak = valley = value
            valley_index = None
        elif value < valley:
            valley, valley_index = value, index
    if value >= rule.favorable_close and value >= peak * rule.retained_fraction:
        outcome = Outcome.HEALTHY
    elif value <= -rule.adverse_close:
        outcome = Outcome.DETERIORATING
    else:
        outcome = Outcome.UNRESOLVED
    return PathMeasure(sample.cohort, sample.market.unit, mfe, mae, tuple(recovered),
                       max((result.depth for result in recovered), default=None),
                       peak - value, value, drawdown, outcome)


@dataclass(frozen=True)
class ExecutionCosts:
    entry: float
    exit: float

    def __post_init__(self):
        if not _number(self.entry, minimum=0) or not _number(self.exit, minimum=0):
            raise ValueError("Explicit nonnegative entry and exit costs are required.")


@dataclass(frozen=True)
class ReplayPolicy:
    unit: str
    distance: float
    activation: float
    costs: ExecutionCosts

    def __post_init__(self):
        if (not isinstance(self.unit, str) or not self.unit
                or not _number(self.distance, minimum=0) or self.distance <= 0
                or not _number(self.activation, minimum=0) or not isinstance(self.costs, ExecutionCosts)):
            raise ValueError("A replay policy requires a positive distance and explicit quote-unit costs.")


@dataclass(frozen=True)
class ReplayMeasure:
    stopped: bool
    exit_observed_at: datetime | None
    trend_survival: bool | None
    premature_exit: bool | None
    deterioration_exit: bool | None
    retained_excursion: float
    giveback: float
    operational: bool = False


def replay(sample: TrendSample, policy: ReplayPolicy, rule: OutcomeRule) -> ReplayMeasure:
    """A conservative historical comparison, not an executable fill or stop.

    Ratchet after publication, never using highs of the same bar to improve a
    stop applied in that bar. An adverse gap fills at the worse open.
    """
    if sample.cohort is not Cohort.ENTRY_KNOWN or sample.setup.direction is not sample.direction:
        raise ValueError("Replay requires a direction observable at entry.")
    if sample.market.unit != policy.unit:
        raise ValueError("Replay and instrument quote units must match.")
    side, entry = sample.direction.sign, sample.bars[0].open
    cost = policy.costs.entry + policy.costs.exit
    peak = held_peak = 0.0
    queue = []
    stopped = False
    exit_at = None
    for bar in sample.bars:
        while queue and queue[0][0] <= bar.opens_at:
            _, favorable = heappop(queue)
            peak = max(peak, favorable)
        open_move = side * (bar.open - entry)
        good, bad = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        held_peak = max(held_peak, open_move)
        trail = peak - policy.distance
        if peak >= policy.activation and side * (bad - entry) <= trail:
            retained = min(open_move, trail) - cost
            stopped = True
            exit_at = bar.known_at
            break
        favorable = side * (good - entry)
        held_peak = max(held_peak, favorable)
        heappush(queue, (bar.known_at, favorable))
        retained = side * (bar.close - entry) - cost
    outcome = measure_path(sample, rule).outcome
    return ReplayMeasure(stopped, exit_at, not stopped if outcome is Outcome.HEALTHY else None,
                         stopped if outcome is Outcome.HEALTHY else None,
                         stopped if outcome is Outcome.DETERIORATING else None, retained, held_peak - retained)


@dataclass(frozen=True)
class TrendSplit:
    fit: tuple[TrendSample, ...]
    development: tuple[TrendSample, ...]
    holdout: tuple[TrendSample, ...]
    purged: int
    holdout_id: str


def chronological_split(samples: Iterable[TrendSample], *, fit_before: datetime, holdout_from: datetime,
                        holdout_id: str) -> TrendSplit:
    """Purge windows crossing publication cutoffs and de-overlap each cohort.

    One series, horizon and direction per experiment. Identifying a holdout
    does not make repeated reuse untouched; the operator must seal it.
    """
    split, holdout = _utc(fit_before), _utc(holdout_from)
    if split >= holdout or not isinstance(holdout_id, str) or not holdout_id.strip():
        raise ValueError("Distinct fit/development cutoffs and a holdout ID are required.")
    path = sorted(samples, key=lambda item: (item.start, item.available_at))
    if any(sample.cohort is not Cohort.ENTRY_KNOWN for sample in path):
        raise ValueError("Descriptive cohorts cannot enter chronological replay.")
    if len({(x.market.identity, x.horizon, x.direction) for x in path}) > 1:
        raise ValueError("One instrument series, horizon, and direction per experiment.")
    bins = [[], [], []]
    purged = 0
    for sample in path:
        first, last = sample.start, sample.available_at
        if last < split:
            group = bins[0]
        elif first >= split and last < holdout:
            group = bins[1]
        elif first >= holdout:
            group = bins[2]
        else:
            purged += 1
            continue
        if group and group[-1].available_at > first:
            purged += 1
            continue
        group.append(sample)
    return TrendSplit(*(tuple(group) for group in bins), purged, holdout_id)


@dataclass(frozen=True)
class VolatilityObservation:
    instrument: str
    series: str
    unit: str
    observed_at: datetime
    known_at: datetime
    value: float

    def __post_init__(self):
        for name in ("observed_at", "known_at"):
            object.__setattr__(self, name, _utc(getattr(self, name)))
        if self.observed_at > self.known_at or not _number(self.value, minimum=0):
            raise ValueError("Volatility requires a finite, point-in-time observation.")

    @property
    def identity(self):
        return self.instrument, self.series, self.unit


@dataclass(frozen=True)
class VolatilityPlan:
    """Prespecified one-candidate gate. Do not sweep plans on the same holdout."""

    costs: ExecutionCosts
    outcome: OutcomeRule
    activation: float
    max_age: timedelta
    min_fit_per_regime: int = 12
    min_holdout: int = 30
    recent_count: int = 20
    block_size: int = 5
    minimum_gain: float = 0.0
    alpha: float = 0.05

    def __post_init__(self):
        if (not isinstance(self.costs, ExecutionCosts) or not isinstance(self.outcome, OutcomeRule)
                or not _number(self.activation, minimum=0) or not _number(self.minimum_gain, minimum=0)
                or not _number(self.alpha, minimum=0) or not 0 < self.alpha <= 0.05
                or not isinstance(self.max_age, timedelta) or self.max_age <= timedelta(0)
                or any(type(n) is not int or n < 2 for n in (
                    self.min_fit_per_regime, self.min_holdout, self.recent_count, self.block_size
                ))):
            raise ValueError("Invalid predeclared volatility plan or statistical gates.")


@dataclass(frozen=True)
class VolatilityAssessment:
    holdout_id: str
    status: str
    reason: str
    long_term_volatility_median: float | None = None
    recent_volatility_median: float | None = None
    current_observation: VolatilityObservation | None = None
    fit_baseline_width: float | None = None
    fit_low_width: float | None = None
    fit_high_width: float | None = None
    holdout_count: int = 0
    holdout_block_count: int = 0
    mean_net_gain: float | None = None
    block_sign_p: float | None = None
    current_regime_holdout_count: int = 0
    current_regime_block_sign_p: float | None = None
    research_current_width: float | None = None
    operational: bool = False


def _nearest_p75(values):
    ordered = sorted(values)
    return ordered[(3 * len(ordered) + 3) // 4 - 1]


def _block_check(gains, plan):
    blocks = [mean(gains[start : start + plan.block_size]) for start in
              range(0, len(gains) - plan.block_size + 1, plan.block_size)]
    wins = sum(gain > plan.minimum_gain for gain in blocks)
    informative = sum(gain != plan.minimum_gain for gain in blocks)
    sign_p = (sum(comb(informative, k) for k in range(wins, informative + 1)) / 2 ** informative
              if informative else None)
    return len(blocks), sign_p


def assess_volatility(split: TrendSplit, observations: Iterable[VolatilityObservation], *,
                      current: VolatilityObservation | None, as_of: datetime, plan: VolatilityPlan) -> VolatilityAssessment:
    """Compare one fitted regime-width candidate with a fixed fit-only baseline.

    Only pre-entry observations can select a width. Whole consecutive holdout
    blocks are used in a one-sided sign check; serial dependence can persist,
    so even a passing comparison is research-only and not an operating stop.
    """
    cutoff = _utc(as_of)
    rows = split.fit + split.development + split.holdout
    if not rows:
        return VolatilityAssessment(split.holdout_id, "insufficient_evidence", "No complete chronological replay cohorts.")
    if (any(sample.cohort is not Cohort.ENTRY_KNOWN for sample in rows)
            or len({(x.market.identity, x.horizon, x.direction) for x in rows}) != 1
            or any(a.available_at > b.start for a, b in zip(rows, rows[1:]))):
        raise ValueError("The assessment requires one non-overlapping entry-known series and horizon.")
    identity = rows[0].market.identity
    observed_rows = sorted(
        (row for row in observations if row.identity == identity and row.known_at <= cutoff and row.value > 0),
        key=lambda x: (x.known_at, x.observed_at),
    )
    by_observed_at = {}
    actual = {}
    offset = 0
    latest_observation = None
    for sample in rows:
        while offset < len(observed_rows) and observed_rows[offset].known_at <= sample.start:
            reference = observed_rows[offset]
            previous = by_observed_at.get(reference.observed_at)
            if previous is not None and previous.known_at == reference.known_at and previous.value != reference.value:
                raise ValueError("Conflicting same-time volatility publications.")
            by_observed_at[reference.observed_at] = reference
            if latest_observation is None or reference.observed_at >= latest_observation:
                latest_observation = reference.observed_at
            offset += 1
        if latest_observation is not None and sample.available_at <= cutoff:
            last = by_observed_at[latest_observation]
            if sample.start - last.observed_at <= plan.max_age:
                actual[sample.start] = last.value
    recent = [actual[sample.start] for sample in rows if sample.start in actual][-plan.recent_count:]
    fit = [(sample, actual[sample.start]) for sample in split.fit if sample.start in actual]
    matched_current = (current if current and current.identity == identity and current.known_at <= cutoff
                       and cutoff - current.observed_at <= plan.max_age and current.value > 0 else None)
    summary = dict(long_term_volatility_median=median([v for _, v in fit]) if fit else None,
                   recent_volatility_median=median(recent) if recent else None, current_observation=matched_current)
    if not fit:
        return VolatilityAssessment(split.holdout_id, "insufficient_evidence", "No timely fit-period volatility inputs.", **summary)
    threshold = summary["long_term_volatility_median"]
    groups = [[], []]
    for sample, vol in fit:
        stats = measure_path(sample, plan.outcome)
        if stats.outcome is Outcome.HEALTHY and stats.largest_nonterminal_retracement:
            groups[int(vol > threshold)].append(stats.largest_nonterminal_retracement)
    if min(map(len, groups)) < plan.min_fit_per_regime:
        return VolatilityAssessment(split.holdout_id, "insufficient_evidence",
                                    "Fit recovery evidence is too thin in at least one volatility regime.", **summary)
    low, high = (_nearest_p75(group) for group in groups)
    baseline = _nearest_p75(groups[0] + groups[1])
    summary.update(fit_baseline_width=baseline, fit_low_width=low, fit_high_width=high)
    paired = []
    by_regime = [[], []]
    for sample in split.holdout:
        vol = actual.get(sample.start)
        if vol is None:
            continue
        base = ReplayPolicy(identity[2], baseline, plan.activation, plan.costs)
        regime = int(vol > threshold)
        variant = ReplayPolicy(identity[2], high if regime else low, plan.activation, plan.costs)
        gain = (replay(sample, variant, plan.outcome).retained_excursion -
                replay(sample, base, plan.outcome).retained_excursion)
        paired.append(gain)
        by_regime[regime].append(gain)
    block_count, sign_p = _block_check(paired, plan)
    summary.update(holdout_count=len(paired), holdout_block_count=block_count,
                   mean_net_gain=mean(paired) if paired else None, block_sign_p=sign_p)
    if len(paired) < plan.min_holdout or block_count < 5:
        return VolatilityAssessment(split.holdout_id, "insufficient_evidence", "Too few complete untouched holdout blocks.", **summary)
    if sign_p is None or sign_p > plan.alpha or summary["mean_net_gain"] <= plan.minimum_gain:
        return VolatilityAssessment(split.holdout_id, "rejected", "The candidate did not clear the predeclared holdout gate.", **summary)
    width = None
    reason = "One prespecified historical comparison cleared the gate."
    if matched_current is not None:
        regime = int(matched_current.value > threshold)
        gains = by_regime[regime]
        nblocks, regime_p = _block_check(gains, plan)
        summary.update(current_regime_holdout_count=len(gains), current_regime_block_sign_p=regime_p)
        # Correct for checking two possible regimes. A passing overall result
        # never makes an unrepresented current regime eligible by default.
        if (len(gains) >= plan.min_holdout and nblocks >= 5 and regime_p is not None
                and regime_p <= plan.alpha / 2 and mean(gains) > plan.minimum_gain):
            width = high if regime else low
    if width is None:
        reason += " No current-regime reference qualified."
    return VolatilityAssessment(split.holdout_id, "research_qualified", reason, research_current_width=width, **summary)
