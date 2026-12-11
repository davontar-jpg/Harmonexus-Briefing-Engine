from datetime import datetime, timezone
from pathlib import Path

import pytest
import pandas as pd
from streamlit.testing.v1 import AppTest

from hbe_v6 import terminal_source as source
from hbe_v6.terminal_navigation import DESTINATIONS, find_instruments, note_recent, parse_route

ENTRY = Path(__file__).resolve().parents[1] / "v6_terminal.py"


def _app(monkeypatch, fixture="base", query=None):
    monkeypatch.setattr(source, "requested_fixture", lambda: fixture)
    view = AppTest.from_file(str(ENTRY))
    if query:
        view.query_params.update(query)
    return view.run()


def _html(app):
    return "\n".join(e.proto.body for e in app.get("html"))


def test_direct_route_and_directory_match_by_internal_symbol_or_full_name():
    assert parse_route({"instrument": ["xagusd", "gold"]}) == ("instrument", "GOLD", False)
    assert parse_route({"view": "compare", "instrument": "btc"}) == ("compare", "XAGUSD", True)
    assert find_instruments("  Silver ") == ("XAGUSD",)
    assert find_instruments("Nasdaq")[0] == "NAS100"
    assert find_instruments("US10Y") == ("US10Y",)
    assert not find_instruments("not-listed")
    assert note_recent(("XAGUSD", "GOLD", "DXY", "COPPER", "PLATINUM"), "US2Y") == (
        "US2Y", "XAGUSD", "GOLD", "DXY", "COPPER"
    )


def test_all_workspaces_keep_shell_and_active_instrument(monkeypatch):
    app = _app(monkeypatch, query={"view": "instrument", "instrument": "GOLD"})
    assert not app.exception and app.session_state["hbe_active_instrument"] == "GOLD"
    for route, title in DESTINATIONS.items():
        app = app.radio(key="hbe_active_view").set_value(route).run()
        assert not app.exception, (route, app.exception)
        assert title.replace("&", "&amp;") in _html(app)
        assert "Harmonexus" in _html(app) and "LOCAL PREVIEW · SYNTHETIC" in _html(app)
        assert app.session_state["hbe_active_instrument"] == "GOLD"
    assert app.query_params["view"] == ["observatory"]
    assert app.query_params["instrument"] == ["GOLD"]


def test_search_switches_main_briefing_and_keeps_favorites(monkeypatch):
    app = _app(monkeypatch, query={"instrument": "XAGUSD"})
    assert 'id="hx-instrument-title">Silver</h1>' in _html(app)
    app = app.button(key="hbe_toggle_favorite").click().run()
    assert app.session_state["hbe_favorite_instruments"] == ("XAGUSD",)
    app = app.text_input(key="hbe_instrument_search").set_value("Gold").run()
    assert app.button(key="hbe_instrument_search_GOLD")
    app = app.button(key="hbe_instrument_search_GOLD").click().run()
    assert not app.exception
    assert "GOLD" in _html(app) and 'id="hx-instrument-title">Gold</h1>' in _html(app)
    assert app.query_params["instrument"] == ["GOLD"]
    assert app.session_state["hbe_favorite_instruments"] == ("XAGUSD",)
    assert app.session_state["hbe_recent_instruments"] == ("GOLD", "XAGUSD")
    app = app.button(key="hbe_instrument_flagship_XAGUSD").click().run()
    assert 'id="hx-instrument-title">Silver</h1>' in _html(app)
    assert app.text_input(key="hbe_instrument_search").value == ""


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [("stale", "Silver observation stale"), ("failure", "Silver observation unavailable"),
     ("empty", "No published snapshot")],
)
def test_simulated_degraded_source_labels_without_verified_price(monkeypatch, fixture, expected):
    app = _app(monkeypatch, fixture=fixture, query={"instrument": "XAGUSD"})
    assert not app.exception
    assert expected in _html(app)
    assert "29.18" not in _html(app)
    assert "LOCAL PREVIEW · SYNTHETIC" in _html(app)


def test_credentials_missing_never_falls_back_to_synthetic(monkeypatch):
    monkeypatch.setattr(source, "_configured_connection", lambda: None)
    result = source.acquire_source(now=datetime(2026, 12, 11, tzinfo=timezone.utc))
    assert not result.fixture and len(result.instruments) == 19 and result.latest_publication is None
    app = _app(monkeypatch, fixture=None, query={"instrument": "XAGUSD"})
    assert not app.exception and "Source not configured" in _html(app)
    assert "No market values are shown" in _html(app)
    assert "29.18" not in _html(app) and "LOCAL PREVIEW" not in _html(app)


def test_connection_failure_is_redacted_without_fixture_fallback(monkeypatch):
    monkeypatch.setattr(source, "_configured_connection", lambda: ("test", {"private_key": "sentinel"}))

    def fail(*args):
        raise RuntimeError("sensitive-provider-error")

    monkeypatch.setattr(source, "read_live_frames", fail)
    app = _app(monkeypatch, fixture=None, query={"instrument": "XAGUSD"})
    html = _html(app)
    assert not app.exception
    assert "Provider read failed" in html and "no sample values" in html
    assert "sensitive-provider-error" not in html and "sentinel" not in html and "29.18" not in html


def test_configured_read_projects_workspace_from_workbook_rows_not_fixture(monkeypatch):
    now = datetime(2026, 12, 11, 17, tzinfo=timezone.utc)
    history = pd.DataFrame([{"Instrument": "US2Y", "As Of": "2026-12-10T16:00:00Z"}])
    frames = {
        "Instrument_Scores": pd.DataFrame([{
            "Instrument": "US2Y", "As Of": "2026-12-11T16:40:00Z", "Direction": "Bullish",
            "Strength": 4.9, "Directional Score": 2.1, "Confidence": 57,
        }]),
        "Score_History": history,
    }
    reads = []

    def read(*args):
        reads.append(args[0])
        return frames

    monkeypatch.setattr(source, "_configured_connection", lambda: ("mock-workbook-id", {}))
    monkeypatch.setattr(source, "read_live_frames", read)
    result = source.acquire_source(now=now)
    assert reads == ["mock-workbook-id"]
    assert result.connection == "ready" and not result.fixture and result.history is history
    assert result.latest_publication.isoformat() == "2026-12-11T16:40:00+00:00"
    assert result.instruments["US2Y"].evidence["directional_score"].value["signed_calibrated"] == 4.9
    assert result.instruments["XAGUSD"].evidence["price_observation"].value is None
