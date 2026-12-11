from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from hbe_v6.analytics_analogs import (
    AnalogFeature, AnalogFrame, AnalogPlan, AnalogSample, describe_analogs, qualify_analog_study,
)

T = datetime(2020, 1, 1, tzinfo=timezone.utc)


def when(i):
    return T + timedelta(days=i)


def plan(**updates):
    base = dict(study_id="predeclared-test", instrument="GOLD", horizon="daily", unit="pct",
                feature_scales={"volatility": 1.0, "position_in_range": 1.0},
                frozen_at=when(60), evaluation_start=when(61), evaluation_end=when(101),
                minimum_fit=40, minimum_holdout=20, neighbors=8, scope="fixture")
    return AnalogPlan(**{**base, **updates})


def row(i, *, reverse=False, scope="fixture"):
    stamp = when(i)
    feature = AnalogFeature((i % 2) * .5, stamp - timedelta(minutes=1), stamp)
    rate = -1.0 if i % 2 else 1.0
    return AnalogSample(AnalogFrame("GOLD", stamp, {"volatility": feature, "position_in_range": feature}),
                        "daily", "pct", -rate if reverse else rate,
                        stamp + timedelta(hours=1), stamp + timedelta(hours=2),
                        source="explicit fixture", authorized=True, scope=scope)


def test_frozen_fit_beats_simple_baseline_only_for_a_sufficient_untouched_fixture():
    spec = plan()
    result = qualify_analog_study([row(i) for i in range(101)], spec, as_of=when(102))
    assert result.status == "fixture_supported"
    diagnostics = result.diagnostics()
    assert diagnostics["fit_n"] == 60 and diagnostics["evaluated_n"] == 40
    assert diagnostics["baseline_mae"] == 1 and diagnostics["analog_mae"] == 0
    assert diagnostics["operational"] is False
    estimate = describe_analogs(row(102).frame, result)
    assert estimate.qualification == "fixture" and estimate.sample_size == spec.neighbors
    assert estimate.historical_median == estimate.historical_low == 1.0
    assert estimate.cohort_through < spec.frozen_at
    assert describe_analogs(row(90).frame, result) is None
    assert describe_analogs(replace(row(102).frame, instrument="XAGUSD"), result) is None


def test_failed_evaluation_remains_in_diagnostics_and_never_supplies_live_analogs():
    result = qualify_analog_study([row(i, reverse=i >= 60) for i in range(101)], plan(), as_of=when(102))
    assert result.status == "not_qualified"
    assert result.analog_mae > result.baseline_mae
    assert describe_analogs(row(102).frame, result) is None


def test_forward_features_delayed_outcomes_and_unsanctioned_sources_are_excluded():
    candidate = row(25)
    invalid_features = {**candidate.frame.features,
                        "volatility": AnalogFeature(0, when(25), when(26))}
    late = replace(row(59), outcome_end=when(59)+timedelta(hours=2), outcome_available_at=when(62))
    samples = [row(i) for i in range(101) if i not in (24, 25, 59)] + [
        replace(row(24), authorized=False), replace(candidate, frame=replace(candidate.frame, features=invalid_features)),
        late,
    ]
    result = qualify_analog_study(samples, plan(), as_of=when(102))
    assert len(result.fit) == 57 and result.excluded_n >= 3
    assert all(item.outcome_available_at < when(60) for item in result.fit)
    assert all(item.frame.decided_at not in (when(24), when(25), when(59)) for item in result.fit)


def test_missing_features_or_out_of_support_query_never_produce_an_estimate():
    result = qualify_analog_study([row(i) for i in range(101)], plan(max_neighbor_distance=.6), as_of=when(102))
    frame = row(102).frame
    not_comparable = AnalogFeature(10, when(102), when(102))
    assert describe_analogs(replace(frame, features={"volatility": not_comparable}), result) is None
    assert describe_analogs(replace(frame, features={name: not_comparable for name in frame.features}), result) is None
    historical = qualify_analog_study([row(i) for i in range(101)], plan(scope="historical"), as_of=when(102))
    assert historical.status == "insufficient" and not historical.fit


def test_requires_a_completed_evaluation_and_counts_independent_intervals_one_time():
    with pytest.raises(ValueError, match="declared evaluation"):
        qualify_analog_study([], plan(), as_of=when(100))
    with pytest.raises(ValueError, match="Duplicate"):
        qualify_analog_study([row(0), row(0)], plan(), as_of=when(102))
    overlap = replace(row(0), outcome_end=when(2), outcome_available_at=when(3))
    result = qualify_analog_study([overlap, row(1), *[row(i) for i in range(2, 101)]], plan(), as_of=when(102))
    assert len(result.fit) == 59 and when(1) not in {s.frame.decided_at for s in result.fit}
