from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from streamlit.testing.v1 import AppTest

from hbe_v6 import terminal_source
from hbe_v6.analytics_analogs import HistoricalAnalog
from hbe_v6.analytics_capabilities import (
    CAPABILITIES, CapabilityState, QualifiedCoverage, assess_capabilities, capability_matrix, rollout_order,
)
from hbe_v6.analytics_evidence import attach_research_evidence
from hbe_v6.analytics_review import review_coverage
from hbe_v6.analytics_temporal import SessionWindow, TemporalBar, TemporalProfile, VenueCalendar, analyze_temporal
from hbe_v6.contracts import EvidenceStatus
from hbe_v6.snapshot import build_snapshot
from hbe_v6.workspace_silver import silver_analog_validation, silver_overview

NOW = datetime(2026, 12, 11, 19, tzinfo=timezone.utc)
ENTRY = Path(__file__).resolve().parents[1] / "v6_terminal.py"


def universe(mode="live"):
    return build_snapshot((), now=NOW, source_mode=mode)


def test_published_archives_populate_all_nineteen_scoped_profiles_with_no_implied_entitlement():
    items = universe()
    coverage = {key: review_coverage(item) for key, item in items.items()}
    matrix = capability_matrix(items, coverage)
    assert tuple(matrix) == rollout_order()
    assert tuple(matrix)[:3] == ("XAGUSD", "GOLD", "PLATINUM")
    assert len(matrix) == 19 and all(len(rows) == len(CAPABILITIES) == 17 for rows in matrix.values())
    assert all(profile.temporal_cohorts for profile in coverage.values())
    assert not any(row["historical_ohlc"].state is CapabilityState.HISTORICAL for row in matrix.values())
    assert not any(row["operational_validation"].state is CapabilityState.VALIDATED_SCOPE for row in matrix.values())
    assert matrix["DXY"]["live_price"].state is CapabilityState.UNAVAILABLE
    assert matrix["US10Y"]["live_price"].state is CapabilityState.UNSUPPORTED
    assert matrix["XAGUSD"]["trend_preservation"].state is CapabilityState.HISTORICAL
    assert matrix["GOLD"]["trend_preservation"].state is CapabilityState.UNAVAILABLE
    assert matrix["XAGUSD"]["historical_analogs"].state is CapabilityState.UNAVAILABLE
    assert "did not qualify" in matrix["XAGUSD"]["historical_analogs"].limitation
    assert matrix["XAGUSD"]["range_completion"].state is CapabilityState.UNAVAILABLE
    assert matrix["DXY"]["intraday"].state is CapabilityState.UNAVAILABLE


def test_silver_validation_regression_and_no_cross_instrument_reuse_even_if_misrouted():
    items = universe()
    xag = items["XAGUSD"]
    records = silver_analog_validation(xag)
    assert sorted(row[1] for row in records) == [16, 463, 543]
    assert any(analog > baseline for _, _, analog, baseline in records)
    assert "595 pts" in silver_overview(xag)[0] and "601 pts" in silver_overview(xag)[0]
    assert not silver_analog_validation(items["GOLD"])
    wrong_scope = QualifiedCoverage(silver_research=review_coverage(xag).silver_research)
    assert assess_capabilities(items["GOLD"], wrong_scope)["trend_preservation"].state is CapabilityState.UNAVAILABLE
    assert assess_capabilities(items["GOLD"], wrong_scope)["event_conditioning"].state is CapabilityState.UNAVAILABLE


def test_synthetic_or_failed_source_never_confers_live_price_or_execution_status():
    item = terminal_source.acquire_source("base").instruments["XAGUSD"]
    caps = assess_capabilities(item, review_coverage(item))
    assert caps["live_price"].state is CapabilityState.PREVIEW
    assert caps["operational_validation"].state is CapabilityState.UNAVAILABLE
    failed = terminal_source.acquire_source("failure").instruments["XAGUSD"]
    assert assess_capabilities(failed)["live_price"].state is CapabilityState.UNAVAILABLE
    stale = terminal_source.acquire_source("stale").instruments["XAGUSD"]
    assert assess_capabilities(stale)["live_price"].state is CapabilityState.STALE


def test_authorized_result_bridge_respects_identity_units_time_and_existing_score():
    items = universe()
    eur = items["EURUSD"]
    day = date(2026, 12, 10)
    opened = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
    interval = timedelta(hours=1)
    closed = opened + interval
    unit = eur.instrument["price_unit"]
    calendar = VenueCalendar("EURUSD", "Declared study venue", "UTC", unit, day, day,
                             (SessionWindow(day, "Session", opened, closed),), frozenset())
    bar = TemporalBar("EURUSD", unit, "authorized-study", opened, closed, 1.10, 1.12, 1.09, 1.11, closed)
    profile = TemporalProfile(interval, .7, 1.2, 2, "authorized-study", research_authorized=True)
    study = analyze_temporal(calendar, [bar], as_of=closed, profile=profile)
    assert attach_research_evidence(eur, temporal=study) is eur
    updated = attach_research_evidence(eur, temporal=study, authorized_historical=True)
    assert updated.evidence["range_intelligence"].status is EvidenceStatus.HISTORICAL_DESCRIPTIVE
    assert updated.evidence["range_intelligence"].value["completed_periods"]["daily"]["n"] == 1
    assert updated.evidence["directional_score"] is eur.evidence["directional_score"]
    assert updated.evidence["price_observation"] is eur.evidence["price_observation"]
    capability = assess_capabilities(updated)
    assert capability["daily"].state is CapabilityState.HISTORICAL
    assert capability["extreme_timing"].state is CapabilityState.HISTORICAL
    assert capability["live_price"].state is CapabilityState.UNAVAILABLE
    assert attach_research_evidence(eur, temporal=replace(study, price_unit="wrong"), authorized_historical=True) is eur
    assert attach_research_evidence(eur, temporal=replace(study, as_of=NOW+interval), authorized_historical=True) is eur
    assert attach_research_evidence(items["GOLD"], temporal=study, authorized_historical=True) is items["GOLD"]


def test_analog_cannot_appear_in_pre_evaluation_snapshot_or_switch_instrument():
    items = universe()
    gold = items["GOLD"]
    report = HistoricalAnalog("sealed-test", "GOLD", "daily", "percent_return", 12, 1.2, -0.1, 4.0, 0.1,
                              NOW - timedelta(days=90), NOW - timedelta(days=30), NOW)
    coverage = QualifiedCoverage(analog=report)
    assert assess_capabilities(gold, coverage)["historical_analogs"].state is CapabilityState.HISTORICAL
    assert assess_capabilities(items["DXY"], coverage)["historical_analogs"].state is CapabilityState.UNAVAILABLE
    add = attach_research_evidence(gold, analog=report, authorized_historical=True)
    assert add.evidence["historical_analogs"].status is EvidenceStatus.HISTORICAL_DESCRIPTIVE
    for changed in (replace(report, available_at=NOW+timedelta(days=1)), replace(report, qualification="fixture")):
        assert attach_research_evidence(gold, analog=changed, authorized_historical=True) is gold


def test_observatory_matrix_opens_in_app_and_keeps_observed_and_historical_distinct(monkeypatch):
    monkeypatch.setattr(terminal_source, "requested_fixture", lambda: "base")
    app = AppTest.from_file(str(ENTRY))
    app.query_params.update({"view": "observatory"})
    app.session_state["v6_universal_capabilities"] = True
    app.run()
    assert not app.exception
    html = " ".join(node.proto.body for node in app.get("html"))
    assert "Instrument qualification counts" in html and "Analytical capability evidence" in html
    assert "XAGUSD" in html and "Synthetic" in html and "Validated scope" in html
