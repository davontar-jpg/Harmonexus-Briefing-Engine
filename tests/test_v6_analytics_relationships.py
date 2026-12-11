"""Deterministic, offline tests of instrument evidence and research qualification."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import exp
from random import Random

import pytest

from hbe_v6.analytics_relationships import (
    Authority, MarketInterval, MarketSeries, PairResearchSpec, RegimeTag,
    SourceMode, Transform, evaluate_relationships, relationship_definitions, relationship_summary,
)
from hbe_v6.registry import load_registry


ORIGIN = datetime(2026, 8, 1, tzinfo=timezone.utc)
STEP = timedelta(hours=1)
PAIR = (("XAGUSD", "GOLD"),)


def _span(index, change, *, transform=Transform.LOG_RETURN, delay=timedelta(0), shift=timedelta(0), start=100):
    left = ORIGIN + index * STEP + shift
    right = left + STEP
    end = start * exp(change) if transform is Transform.LOG_RETURN else start + change / 100
    return MarketInterval(left, right, right + delay, start, end)


def _series(symbol, changes, *, transform=Transform.LOG_RETURN, skip=(), delay=timedelta(0),
            origin_shift=timedelta(0), basis=None, mode=SourceMode.HISTORICAL, authorized=True):
    intervals = tuple(_span(i, x, transform=transform, delay=delay, shift=origin_shift,
                            start=4.1 if transform is Transform.YIELD_BP else 100)
                      for i, x in enumerate(changes) if i not in skip)
    return MarketSeries(symbol, transform, intervals, "test-source", authorized, mode, basis)


def _plan(train=121, end=245, **kwargs):
    return PairResearchSpec(ORIGIN + train * STEP, ORIGIN + end * STEP, **kwargs)


def _lead_data():
    randomizer = Random(817)
    a = [randomizer.uniform(-0.02, 0.02) for _ in range(245)]
    b = [0.002, *a[:-1]]
    return a, b


def test_fundamental_registry_uses_instrument_identity_and_does_not_promote_factors():
    catalog = relationship_definitions()
    registry = load_registry()
    assert tuple(catalog) == tuple(registry) and len(catalog) == 19
    assert all(definition.instrument == instrument and definition.authority is not Authority.VALIDATED_PRODUCTION_FACTOR
               for instrument, entries in catalog.items() for definition in entries)
    silver = catalog["XAGUSD"]
    assert any("FRED:DFII10" in row.source_refs and row.authority is Authority.ECONOMIC_CONTEXT for row in silver)
    assert any(row.peer == "DXY" and row.authority is Authority.EMPIRICAL_RESEARCH for row in silver)
    assert any("cftc_legacy:" in source for row in silver for source in row.source_refs)
    assert all(row.peer is None for row in catalog["GBPJPY"])
    assert any(row.key == "bilateral_rates" and row.source_refs == () for row in catalog["EURJPY"])
    assert any("FRED" in source.upper() and "DGS10" in source for row in catalog["NAS100"] for source in row.source_refs)


def test_yield_basis_points_are_not_spot_growth_or_raw_level_correlations():
    first = [1.0, -2.0, 4.0, -1.5] * 20
    second = [2.0 * n for n in first]
    pairs = (("US2Y", "US10Y"),)
    research = evaluate_relationships({
        "US2Y": _series("US2Y", first, transform=Transform.YIELD_BP),
        "US10Y": _series("US10Y", second, transform=Transform.YIELD_BP),
    }, pairs, _plan(40, 80, lags=(0,), min_train=20, min_holdout=20))[0]
    assert research.train.correlation == pytest.approx(1)
    assert research.holdout.agreement == 1 and research.holdout.divergence == 0
    assert research.holdout.relative_unit == "bps"
    assert research.holdout.relative_change == pytest.approx(sum(a - b for a, b in zip(first[40:], second[40:])))
    with pytest.raises(ValueError, match="yield"):
        _series("US2Y", first)


def test_exact_matching_no_sampling_around_calendar_or_eligible_publication_gaps():
    first, second = _lead_data()
    spec = _plan(end=100, train=50, min_train=8, min_holdout=8)
    market = {"XAGUSD": _series("XAGUSD", first), "GOLD": _series("GOLD", second, origin_shift=timedelta(minutes=1))}
    absent = evaluate_relationships(market, PAIR, spec)[0]
    assert absent.status == "insufficient_history" and absent.holdout.n == 0
    market["GOLD"] = _series("GOLD", second, skip=(51, 52, 90), delay=timedelta(minutes=5))
    different = evaluate_relationships(market, PAIR, spec)[0]
    assert different.holdout.n == 46  # Three missing spans and final bar published after the cutoff.
    assert all(point.known_at >= point.interval_end for point in different.rolling)
    assert different.lag_finding.matched_intervals == 1 and different.lag_finding.holdout.n == 43
    # Publication delay on the follower does not invalidate it as a later
    # outcome. The *leader*, however, must be available at the target's start.
    market["XAGUSD"] = _series("XAGUSD", first, delay=timedelta(minutes=5))
    spec_lag = replace(spec, lags=(1,))
    assert evaluate_relationships(market, PAIR, spec_lag)[0].lag_finding is None


def test_chronological_lag_selection_and_out_of_sample_baseline_without_promoting_research():
    first, second = _lead_data()
    prices = {"XAGUSD": _series("XAGUSD", first, basis="same USD close-return construction"),
              "GOLD": _series("GOLD", second, basis="same USD close-return construction")}
    study = evaluate_relationships(prices, PAIR, _plan(lags=(-1, 0, 1)))[0]
    finding = study.lag_finding
    assert study.authority is Authority.EMPIRICAL_RESEARCH
    assert finding.matched_intervals == 1
    assert finding.training.correlation == pytest.approx(1) and finding.holdout.correlation == pytest.approx(1)
    assert finding.evaluation == "holdout_supported_research" and study.family_size == 3
    assert finding.family_adjusted_diagnostic == pytest.approx(finding.diagnostic_p * 3)
    assert finding.direction_baseline.research_accuracy == 1
    assert finding.direction_baseline.excess_accuracy > 0
    assert study.holdout.relative_unit == "relative_return_pct"
    assert "matched interval" in relationship_summary(study) and "Research only" in relationship_summary(study)

    prices["GOLD"] = _series("GOLD", [*second[:121], *(-value for value in second[121:])])
    reversal = evaluate_relationships(prices, PAIR, _plan(lags=(-1, 0, 1)))[0]
    assert reversal.lag_finding.matched_intervals == 1
    assert reversal.lag_finding.training == finding.training
    assert reversal.lag_finding.holdout.correlation == pytest.approx(-1)
    assert reversal.lag_finding.evaluation == "not_replicated"
    assert reversal.holdout.relative_change is None


def test_multiple_comparison_family_includes_data_missing_hypotheses_and_hides_reversed_duplicates():
    first, second = _lead_data()
    prices = {"XAGUSD": _series("XAGUSD", first), "GOLD": _series("GOLD", second)}
    all_pairs = (("XAGUSD", "GOLD"), ("GOLD", "DXY"), ("GOLD", "EURUSD"))
    spec = _plan(lags=(-2, -1, 0, 1, 2))
    silver, unavailable, _ = evaluate_relationships(prices, all_pairs, spec)
    assert unavailable.status == "unavailable"
    assert silver.family_size == unavailable.family_size == 15
    assert silver.lag_finding.family_adjusted_diagnostic > 0.05
    assert silver.lag_finding.evaluation == "insufficient_test_resolution"
    assert unavailable.plan_key == silver.plan_key
    with pytest.raises(ValueError, match="duplicates"):
        evaluate_relationships(prices, (("XAGUSD", "GOLD"), ("GOLD", "XAGUSD")), spec)


def test_observable_regimes_not_retrospective_labels_or_multiple_comparison_claims():
    first, second = _lead_data()
    market = {"XAGUSD": _series("XAGUSD", first), "GOLD": _series("GOLD", second)}
    labels = tuple(RegimeTag("XAGUSD", ORIGIN + i * STEP, ORIGIN + i * STEP - timedelta(minutes=15),
                             "risk-on" if i % 2 == 0 else "risk-off")
                   for i in range(245))
    late = tuple(RegimeTag("XAGUSD", label.interval_start, label.interval_start + timedelta(minutes=15), "future")
                 for label in labels)
    conflicting = RegimeTag("XAGUSD", ORIGIN, ORIGIN, "another-state")
    result = evaluate_relationships(market, PAIR, _plan(lags=(0,)), regimes=(*labels, *late, conflicting))[0]
    assert {item.label for item in result.regimes} == {"risk-on", "risk-off"}
    assert max(item.training.n for item in result.regimes) <= 60
    assert sum(item.training.n for item in result.regimes) == result.train.n - 1
    assert all(item.holdout.n >= 30 for item in result.regimes)


def test_stale_revisions_shadow_modes_and_authorization_cannot_create_confirmation():
    first, second = _lead_data()
    market = {"XAGUSD": _series("XAGUSD", first), "GOLD": _series("GOLD", second, authorized=False)}
    plan = _plan(lags=(1,))
    unavailable = evaluate_relationships(market, PAIR, plan)[0]
    assert unavailable.status == "unavailable" and unavailable.lag_finding is None
    market["XAGUSD"] = replace(market["XAGUSD"], mode=SourceMode.SHADOW)
    market["GOLD"] = replace(market["GOLD"], mode=SourceMode.SHADOW, authorized=True)
    shadow = evaluate_relationships(market, PAIR, plan)[0]
    assert shadow.status == "shadow_only" and shadow.authority is Authority.SHADOW_RESEARCH
    assert shadow.lag_finding.evaluation == "shadow_only"
    assert "no production factor" in relationship_summary(shadow)
    market["GOLD"] = replace(market["GOLD"], mode=SourceMode.HISTORICAL)
    assert evaluate_relationships(market, PAIR, plan)[0].reason == "Different source modes cannot be blended."
    market["XAGUSD"] = replace(market["XAGUSD"], mode=SourceMode.HISTORICAL)
    baseline = evaluate_relationships(market, PAIR, plan)[0]
    unavailable_late = _span(246, 0.5)
    market["XAGUSD"] = replace(market["XAGUSD"], intervals=(*market["XAGUSD"].intervals, unavailable_late))
    assert evaluate_relationships(market, PAIR, plan)[0] == baseline


def test_invalid_streams_fail_explicitly_and_flat_returns_are_not_agreement():
    a = _span(0, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(a, known_at=a.known_at.replace(tzinfo=None))
    with pytest.raises(ValueError, match="chronological order"):
        replace(a, known_at=a.start)
    with pytest.raises(ValueError, match="non-overlapping"):
        MarketSeries("XAGUSD", Transform.LOG_RETURN, (a, a), "test-source", True)
    with pytest.raises(ValueError, match="positive"):
        MarketSeries("XAGUSD", Transform.LOG_RETURN, (replace(a, start_value=0),), "test-source", True)
    market = {"XAGUSD": _series("XAGUSD", [0.0] * 245), "GOLD": _series("GOLD", [0.0] * 245)}
    study = evaluate_relationships(market, PAIR, _plan(lags=(0,)))[0]
    assert study.train.n > 0 and study.train.nonflat == 0
    assert study.train.correlation is None and study.train.agreement is None
    assert study.status == "insufficient_variation" and study.lag_finding is None
    assert "no relationship is asserted" in relationship_summary(study)
