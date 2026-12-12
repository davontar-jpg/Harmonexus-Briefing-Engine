"""Character 03 boundary and shell acceptance without production credentials."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from hbe_v6 import terminal_source
from hbe_v6.contracts import EvidenceStatus
from hbe_v6.snapshot import build_snapshot
from hbe_v6.terminal_instrument import WORKSPACE_TABS, _identity
from hbe_v6.workspace_evidence import enrich_workspace
from hbe_v6.workspace_temporal import temporal_cohorts

NOW = datetime(2026, 12, 11, 18, tzinfo=timezone.utc)
ENTRY = Path(__file__).resolve().parents[1] / "v6_terminal.py"
RUNTIME_ID = "HEL-035:2026-12-11T17:45:00Z"


def _item(symbol, source_mode="live", runtime=False):
    import json

    score = {"Instrument": symbol, "As Of": (NOW - timedelta(minutes=20)).isoformat(), "Direction": "Bullish",
             "Strength": 6.2, "Directional Score": 3.9, "Confidence": 58}
    rows = [] if not runtime else [{"Runtime ID": RUNTIME_ID, "Chunk Index": 1, "Chunk Count": 1,
                                   "Payload Chunk": json.dumps(_runtime())}]
    return build_snapshot((score,), now=NOW, source_mode=source_mode, runtime_rows=rows)[symbol]


def _runtime():
    stamp = "2026-12-11T17:45:00Z"
    return {
        "runtime_id": RUNTIME_ID, "runtime_version": "HEL-035.runtime.1.0.0", "target_instrument": "XAGUSD",
        "generated_at": stamp,
        "sections": {"executive_market_assessment": {
            "target_instrument": "XAGUSD", "section_id": "executive_market_assessment", "as_of": stamp,
            "source_status": "partial", "freshness_status": "current",
            "evidence_state": "production_authoritative", "production_effect": "none",
            "dashboard_summary": {
                "paragraph": "Cross-desk evidence favors a measured assessment.",
                "current_market_state": "Transition", "primary_risk": "Participation is not confirmed.",
                "required_confirmation": "Two source-qualified closes above the published boundary.",
                "internal_extra": "Never render this key",
            },
        }},
    }


def _structure(symbol, **updates):
    return {"Asset": symbol, "Last Updated": (NOW - timedelta(minutes=5)).isoformat(),
            "Source": "Workbook structure review", "Quality": "verified", "Auction Phase": "balance",
            "Structural Condition": "intact", "Continuation Condition": "Acceptance above the stated boundary",
            "Invalidation Condition": "Verified acceptance back in the prior range",
            "Inferred Auction Destination": "Session high, hypothesis only", **updates}


def test_idle_workspace_refresh_matches_five_minute_read_cache():
    assert terminal_source.SOURCE_REFRESH_SECONDS == 300
    assert not terminal_source.workspace_refresh_due(205.0, 504.9)
    assert terminal_source.workspace_refresh_due(205.0, 505.0)


def test_published_silver_synthesis_does_not_replace_scoring_or_leak_to_other_instruments():
    original = _item("XAGUSD", runtime=True)
    result = enrich_workspace(original, runtime=_runtime())
    assessment = result.evidence["executive_assessment"]
    assert assessment.status is EvidenceStatus.MODELED
    assert assessment.value["market_state"] == "Transition"
    assert "internal_extra" not in assessment.value
    for key in ("direction", "directional_score", "confidence", "price_observation"):
        assert result.evidence[key] is original.evidence[key]
    gold = enrich_workspace(_item("GOLD"), runtime=_runtime())
    assert gold.evidence["executive_assessment"].status is EvidenceStatus.UNAVAILABLE
    fixture = enrich_workspace(_item("XAGUSD", source_mode="fixture", runtime=True), runtime=_runtime())
    assert fixture.evidence["executive_assessment"].status is EvidenceStatus.UNAVAILABLE


@pytest.mark.parametrize("freshness", ["stale", "delayed"])
def test_stale_or_delayed_synthesis_stays_labeled_with_no_current_text(freshness):
    packet = _runtime()
    packet["sections"]["executive_market_assessment"]["freshness_status"] = freshness
    row = enrich_workspace(_item("XAGUSD", runtime=True), runtime=packet).evidence["executive_assessment"]
    assert row.status is EvidenceStatus.STALE and row.value is None
    assert row.published_at and "withheld" in row.reason


def test_structure_requires_scope_quality_timestamp_and_a_unique_latest_record():
    item = _item("USDJPY")
    result = enrich_workspace(item, structure_rows=[_structure("GOLD"), _structure("USDJPY")])
    thesis = result.evidence["thesis_evolution"]
    assert thesis.status is EvidenceStatus.MODELED and thesis.value["phase"] == "balance"
    assert thesis.value["invalidation"] and not thesis.value["verified_order_book"]
    for rows in (
        [_structure("GOLD")],
        [_structure("USDJPY", Quality="unknown")],
        [_structure("USDJPY", **{"Last Updated": "12/11/2026"})],
        [_structure("USDJPY"), _structure("USDJPY")],
        [_structure("USDJPY"), _structure("USDJPY", Quality="", **{"Last Updated": NOW.isoformat()})],
    ):
        evidence = enrich_workspace(item, structure_rows=rows).evidence["thesis_evolution"]
        assert evidence.status is EvidenceStatus.UNAVAILABLE and evidence.value is None
    old = _structure("USDJPY", **{"Last Updated": (NOW - timedelta(days=2)).isoformat()})
    evidence = enrich_workspace(item, structure_rows=[old]).evidence["thesis_evolution"]
    assert evidence.status is EvidenceStatus.STALE and evidence.value is None


def test_header_never_treats_dollar_bias_or_treasury_yield_as_executable_price():
    dollar = _identity(_item("DXY"))
    assert "Dollar index reading" in dollar and "directional bias is not an index price" in dollar.lower()
    assert "+6.2 / 10" in dollar and "Change from prior score" in dollar
    reference = SimpleNamespace(value=4.19, series="DGS10", observed_on="2026-12-10",
                                state="published_daily", state_label="Published daily")
    yields = _identity(_item("US10Y"), reference)
    assert "Treasury reference yield" in yields and "4.19%" in yields and "not an executable quote" in yields
    assert "DGS10" in yields and "2026-12-10" in yields


def test_instrument_shell_declares_all_six_native_tabs_and_only_renders_executive_by_default(monkeypatch):
    from datetime import datetime, timezone
    from hbe_v6 import workspace_weekly_extremes

    monkeypatch.setattr(terminal_source, "requested_fixture", lambda: "base")
    monkeypatch.setattr(workspace_weekly_extremes, "_now", lambda: datetime(2026, 12, 12, 10, tzinfo=timezone.utc))
    app = AppTest.from_file(str(ENTRY))
    app.query_params.update({"instrument": "XAGUSD"})
    app.run()
    assert not app.exception, app.exception
    assert tuple(tab.label for tab in app.tabs) == WORKSPACE_TABS
    text = " ".join(node.proto.body for node in app.get("html"))
    assert "Executive assessment" in text and "Thesis invalidation" in text
    assert "Change from prior score" in text
    chart_ids = lambda: tuple(chart.proto.id.rsplit('-', 1)[-1] for chart in app.get('plotly_chart'))
    assert chart_ids() == ('wei_plot_XAGUSD_52_high_60',)
    key = "hbe_workspace_tabs_XAGUSD"
    app.session_state[key] = "Price & Auction"
    app.run()
    assert not app.exception and len(chart_ids()) > 1
    app.session_state[key] = "Trend Preservation & Risk"
    app.run()
    text = " ".join(node.proto.body for node in app.get("html"))
    assert not app.exception and chart_ids() == ('wei_plot_XAGUSD_52_high_60',)
    assert "Trend-preservation references" in text and "595" in text and "601" in text
    assert app.session_state["hbe_workspace_divisions"]["XAGUSD"] == "Trend Preservation & Risk"


def test_all_nineteen_instrument_routes_render_without_cross_instrument_trails(monkeypatch):
    from hbe_v6.registry import load_registry

    monkeypatch.setattr(terminal_source, "requested_fixture", lambda: "base")
    for symbol, entry in load_registry().items():
        app = AppTest.from_file(str(ENTRY))
        app.query_params.update({"instrument": symbol})
        app.run()
        assert not app.exception, (symbol, app.exception)
        assert tuple(tab.label for tab in app.tabs) == WORKSPACE_TABS
        html = " ".join(node.proto.body for node in app.get("html"))
        assert entry.display_symbol in html and 'id="hx-instrument-title"' in html
        if symbol != "XAGUSD":
            assert "Silver historical weekly trail" not in html


def test_shared_research_keeps_provider_cohorts_exact_and_daily_only_means_no_intraday():
    gold = temporal_cohorts(_item("GOLD"))
    dollar = temporal_cohorts(_item("DXY"))
    assert gold and all("GOLD" in cohort["alias"] for cohort in gold)
    assert dollar and all(cohort["daily_only"] and "DXY" in cohort["alias"] for cohort in dollar)
    assert not any("Hour" in label or "session" in label for cohort in dollar for label, _ in cohort["conditions"])
    before = build_snapshot((), now=datetime(2026, 6, 1, tzinfo=timezone.utc), source_mode="archive")["GOLD"]
    assert not temporal_cohorts(before)


@pytest.mark.parametrize("scenario", ("stale", "failure", "empty"))
def test_degraded_fixture_cannot_generate_a_chart(scenario):
    from hbe_v6.workspace_auction import fixture_candle_series
    item = terminal_source.acquire_source(scenario).instruments["XAGUSD"]
    assert not fixture_candle_series(item)
