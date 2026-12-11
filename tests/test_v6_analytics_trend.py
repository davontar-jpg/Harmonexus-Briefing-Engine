from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

import pytest

from hbe_v6.analytics_trend import (
    Cohort, Direction, ExecutionCosts, Horizon, Outcome, OutcomeRule, ReplayPolicy, SessionWindow, Setup,
    TrendBar, TrendMarket, TrendSession, VolatilityObservation, VolatilityPlan, assess_volatility,
    build_trend_sample, chronological_split, measure_path, replay,
)


UTC = timezone.utc
HOUR = timedelta(hours=1)
RULE = OutcomeRule(favorable_close=0.1, retained_fraction=0.4, adverse_close=0.1)
INSTRUMENT, SERIES, UNIT = "EURUSD", "fixture-spot", "USD_per_EUR"


def opening(day):
    return datetime.combine(day, time(8), tzinfo=UTC)


def declared_market(days, *, bars_per_day=4, coverage_start=None, coverage_end=None, authorized=True):
    sessions = tuple(TrendSession(day, (SessionWindow(opening(day), opening(day) + bars_per_day * HOUR),))
                     for day in days)
    first, last = coverage_start or days[0], coverage_end or days[-1]
    closed = frozenset(first + timedelta(days=i) for i in range((last-first).days+1)) - set(days)
    return TrendMarket(INSTRUMENT, SERIES, UNIT, "declared fixture exchange", "America/New_York",
                       first, last, HOUR, sessions, authorized, closed_days=closed)


def bar(moment, opened, closed, *, high=None, low=None, delay=timedelta(0)):
    return TrendBar(INSTRUMENT, SERIES, UNIT, moment, moment + HOUR, moment + HOUR + delay,
                    opened, max(opened, closed) if high is None else high,
                    min(opened, closed) if low is None else low, closed)


def path(day, closes):
    return tuple(bar(opening(day) + HOUR * i, previous, current)
                 for i, (previous, current) in enumerate(zip((100, *closes), closes)))


def sample(market, bars, day, direction=Direction.BULLISH, horizon=Horizon.DAILY, as_of=None):
    start = opening(day)
    return build_trend_sample(market, bars, Setup(start, direction, start if direction else None), horizon,
                              as_of=as_of or datetime(2027, 1, 3, tzinfo=UTC))


def test_holding_lengths_follow_declared_holidays_and_period_coverage():
    days = [date(2026, 11, d) for d in (23, 24, 25, 27, 30)] + [date(2026, 12, d) for d in (1, 2, 3, 4)]
    market = declared_market(days, coverage_start=date(2026, 11, 1), coverage_end=date(2026, 12, 31))
    bars = tuple(b for day in days for b in path(day, (101, 100.5, 101.5, 101)))
    entry = days[2]
    assert sample(market, bars, entry, horizon=Horizon.DAILY).end.date() == entry
    week = sample(market, bars, entry, horizon=Horizon.CALENDAR_WEEK)
    assert week.end.date() == date(2026, 11, 27)
    assert {b.opens_at.date() for b in week.bars} == {days[2], days[3]}
    assert sample(market, bars, entry, horizon=Horizon.MULTI_DAY).end.date() == date(2026, 11, 30)
    assert sample(market, bars, entry, horizon=Horizon.ROLLING_WEEK).end.date() == date(2026, 12, 2)
    assert sample(market, bars, entry, horizon=Horizon.MONTHLY).end.date() == date(2026, 11, 30)
    front = declared_market(days[:4], coverage_start=days[0], coverage_end=days[3])
    assert sample(front, bars, entry, horizon=Horizon.CALENDAR_WEEK) is None
    assert sample(front, bars, entry, horizon=Horizon.MONTHLY) is None
    assert sample(front, bars, entry, horizon=Horizon.ROLLING_WEEK) is None


def test_session_breaks_and_early_close_are_not_missing_bars_or_filled_with_zeros():
    day = date(2026, 11, 27)
    start = opening(day)
    split = TrendSession(day, (SessionWindow(start, start + HOUR), SessionWindow(start + 2 * HOUR, start + 3 * HOUR)))
    market = replace(declared_market([day]), sessions=(split,))
    active = (bar(start, 100, 101), bar(start + 2 * HOUR, 101, 102))
    data = sample(market, active, day)
    assert data is not None and len(data.bars) == 2
    assert data.end == start + 3 * HOUR
    assert sample(market, active[:1], day) is None


def test_unknown_venue_days_are_not_inferred_closed_and_week_start_is_explicit():
    days = (date(2026, 4, 4), date(2026, 4, 5), date(2026, 4, 6))
    market = declared_market(days, coverage_start=date(2026, 3, 29), coverage_end=date(2026, 4, 11))
    with pytest.raises(ValueError, match="explicitly closed"):
        replace(market, closed_days=market.closed_days - {date(2026, 4, 7)})
    sun_start = replace(market, week_start=6)
    bars = tuple(bar_ for day in days for bar_ in path(day, (101, 100.5, 101.5, 101)))
    assert sample(sun_start, bars, days[0], horizon=Horizon.CALENDAR_WEEK).end.date() == days[0]
    assert sample(market, bars, days[0], horizon=Horizon.CALENDAR_WEEK).end.date() == days[1]


def test_source_separation_quality_completeness_and_publication_cutoff_are_fail_closed():
    day = date(2026, 4, 1)
    data = path(day, (101, 100.5, 101.5, 101))
    market = declared_market([day])
    end = data[-1].closes_at
    assert sample(replace(market, historical_use_authorized=False), data, day) is None
    assert sample(market, (*data, data[-1]), day) is None
    assert sample(market, (*data[:3], replace(data[-1], series="another")), day) is None
    assert sample(market, (*data[:3], replace(data[-1], unit="basis_points")), day) is None
    late = (*data[:3], replace(data[-1], known_at=end + HOUR))
    assert sample(market, late, day, as_of=end) is None
    assert sample(market, late, day, as_of=end + HOUR).available_at == end + HOUR
    with pytest.raises(ValueError, match="no later"):
        Setup(opening(day), Direction.BULLISH, opening(day) + HOUR)
    with pytest.raises(ValueError, match="timezone"):
        bar(opening(day).replace(tzinfo=None), 100, 101)


def test_bullish_and_bearish_recoveries_mirror_and_terminal_drawdown_is_not_recovered():
    day = date(2026, 4, 1)
    market = declared_market([day])
    names = (Direction.BULLISH, Direction.BEARISH)
    values = (101, 100.5, 101.6, 100.7)
    for side in names:
        closes = tuple(100 + side.sign * (p - 100) for p in values)
        result = measure_path(sample(market, path(day, closes), day, side), RULE)
        assert result.largest_nonterminal_retracement == pytest.approx(0.5)
        assert result.recovered_retracements[0].market_minutes_to_recover == 60
        assert result.favorable_excursion == pytest.approx(1.6)
        assert result.adverse_excursion == 0
        assert result.terminal_retracement == pytest.approx(0.9)
        assert result.max_close_drawdown == pytest.approx(0.9)
        assert result.outcome is Outcome.HEALTHY
    unrecovered = measure_path(sample(market, path(day, (101, 100.5, 100.4, 100.3)), day), RULE)
    assert unrecovered.largest_nonterminal_retracement is None
    assert unrecovered.terminal_retracement == pytest.approx(0.7)


def test_retrospective_direction_cannot_enter_execution_or_holdout():
    day = date(2026, 4, 1)
    market = declared_market([day])
    retrospective = sample(market, path(day, (99, 98.6, 99.0, 98.5)), day, None)
    assert retrospective.direction is Direction.BEARISH
    assert retrospective.cohort is Cohort.DESCRIPTIVE
    with pytest.raises(ValueError, match="observable at entry"):
        replay(retrospective, ReplayPolicy(UNIT, 1, 0, ExecutionCosts(0, 0)), RULE)
    with pytest.raises(ValueError, match="Descriptive"):
        chronological_split((retrospective,), fit_before=opening(day) + HOUR,
                            holdout_from=opening(day) + 2 * HOUR, holdout_id="first")


def test_replay_ratchets_only_after_publication_and_costs_worst_gap_before_same_bar_favorable():
    day = date(2026, 4, 1)
    start = opening(day)
    market = declared_market([day])
    bars = (bar(start, 100, 104, low=96), bar(start + HOUR, 99, 104, low=98, high=109),
            bar(start + 2 * HOUR, 106, 110), bar(start + 3 * HOUR, 110, 111))
    policy = ReplayPolicy(UNIT, 1, 2, ExecutionCosts(0.2, 0.3))
    original = replay(sample(market, bars, day), policy, RULE)
    assert original.stopped and original.exit_observed_at == start + 2 * HOUR
    assert original.retained_excursion == pytest.approx(-1.5)
    assert original.giveback == pytest.approx(5.5), "Do not reward the same stop bar's favorable print."
    assert original.premature_exit is True and original.trend_survival is False and not original.operational
    delayed = (replace(bars[0], known_at=start + HOUR + timedelta(minutes=30)), *bars[1:])
    later = replay(sample(market, delayed, day), policy, RULE)
    assert later.exit_observed_at == start + 3 * HOUR
    assert later.retained_excursion == pytest.approx(5.5)
    with pytest.raises(ValueError, match="quote units"):
        replay(sample(market, bars, day), replace(policy, unit="broker_points"), RULE)


def test_deterioration_exit_is_a_distinct_truth_condition_not_running_drawdown():
    day = date(2026, 4, 1)
    market = declared_market([day])
    data = sample(market, path(day, (103, 102, 100, 99)), day)
    result = replay(data, ReplayPolicy(UNIT, 1.5, 0, ExecutionCosts(0, 0)), RULE)
    assert result.stopped and result.deterioration_exit
    assert result.premature_exit is None and result.trend_survival is None


def test_chronological_fit_development_holdout_purges_crossovers_and_overlaps():
    days = [date(2026, 4, day) for day in range(1, 9)]
    market = declared_market(days)
    bars = tuple(b for day in days for b in path(day, (101, 100.5, 101.5, 101)))
    rows = [build_trend_sample(market, bars, Setup(opening(day), Direction.BULLISH, opening(day)),
                               Horizon.MULTI_DAY, as_of=opening(days[-1]) + 8 * HOUR, multi_day_sessions=2)
            for day in days[:-1]]
    split = chronological_split(rows, fit_before=opening(days[2]), holdout_from=opening(days[4]), holdout_id="reserved-A")
    assert [r.start.date() for r in split.fit] == days[:1]
    assert [r.start.date() for r in split.development] == days[2:3]
    assert [r.start.date() for r in split.holdout] == [days[4], days[6]]
    assert split.holdout_id == "reserved-A" and split.purged == 3


def experiment(*, favorable_holdout):
    days = [date(2026, 4, day) for day in range(1, 23)]
    market = declared_market(days)
    rows, observations = [], []
    for index, day in enumerate(days):
        start = opening(day)
        fit = index < 8
        volatile = index in (4, 5, 6, 7)
        if fit:
            closes = (105, 102 if volatile else 104, 108, 109)
        else:
            closes = (105, 103, 102, 99) if favorable_holdout else (105, 103, 108, 109)
        rows.append(sample(market, path(day, closes), day))
        vol = start - HOUR
        observations.append(VolatilityObservation(INSTRUMENT, SERIES, UNIT, vol, vol, 4 if volatile else 1))
    split = chronological_split(rows, fit_before=opening(days[8]), holdout_from=opening(days[10]), holdout_id="untouched-1")
    plan = VolatilityPlan(ExecutionCosts(0.05, 0.05), RULE, 0, 4 * HOUR, min_fit_per_regime=4,
                          min_holdout=12, recent_count=5, block_size=2)
    cutoff = opening(days[-1]) + 5 * HOUR
    current = VolatilityObservation(INSTRUMENT, SERIES, UNIT, cutoff - HOUR, cutoff - HOUR, 1)
    return split, observations, plan, cutoff, current


def test_failed_volatility_validation_retains_comparison_and_withholds_adjustment():
    split, obs, plan, cutoff, current = experiment(favorable_holdout=False)
    result = assess_volatility(split, obs, current=current, as_of=cutoff, plan=plan)
    assert result.status == "rejected" and result.operational is False
    assert (result.fit_baseline_width, result.fit_low_width, result.fit_high_width) == (3, 1, 3)
    assert result.holdout_count == 12 and result.mean_net_gain < 0
    assert result.block_sign_p == 1
    assert result.current_observation is current and result.research_current_width is None
    assert result.long_term_volatility_median == 2.5 and result.recent_volatility_median == 1


def test_one_untouched_comparison_can_qualify_research_but_not_an_untested_current_regime():
    split, obs, plan, cutoff, current = experiment(favorable_holdout=True)
    result = assess_volatility(split, obs, current=current, as_of=cutoff, plan=plan)
    assert result.status == "research_qualified" and result.mean_net_gain > 0
    assert result.research_current_width == 1 and not result.operational
    assert result.current_regime_block_sign_p == pytest.approx(1 / 64)
    other = assess_volatility(split, obs, current=replace(current, value=4), as_of=cutoff, plan=plan)
    assert other.status == "research_qualified" and other.research_current_width is None
    assert other.current_regime_holdout_count == 0 and not other.operational


def test_volatility_inputs_are_entry_known_and_current_data_is_not_interchangeable():
    split, obs, plan, cutoff, current = experiment(favorable_holdout=True)
    delay = timedelta(hours=2)  # each first arrives after its own corresponding entry
    late = [replace(v, known_at=v.known_at + delay) for v in obs]
    result = assess_volatility(split, late, current=replace(current, known_at=cutoff + HOUR), as_of=cutoff, plan=plan)
    assert result.status == "insufficient_evidence"
    assert result.fit_baseline_width is None and result.current_observation is None
    different_series = assess_volatility(split, obs, current=replace(current, series="unrelated"), as_of=cutoff, plan=plan)
    assert different_series.current_observation is None and different_series.research_current_width is None
