"""Character 02 review surfaces operate only on supplied evidence and archives."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from hbe_v6.snapshot import build_snapshot
from hbe_v6.terminal_views import _instrument_value, _radar_flags, archived_readings, render_destination

SINCE = datetime(2026, 12, 9, 17, tzinfo=timezone.utc)
RECORD = {"As Of": SINCE.isoformat(), "Instrument": "XAGUSD", "Direction": "Bullish",
          "Confidence": "60", "Strength": "6.0", "Directional Score": "1.8",
          "Material Change": "TRUE", "Score Change": "2.0",
          "Contradictions": '[{"factor":"OI","contribution":-0.2}]'}
_APP = f"""
import streamlit as st
from datetime import datetime
from hbe_v6.snapshot import build_snapshot
from hbe_v6.terminal_views import render_destination
now = datetime.fromisoformat({SINCE.isoformat()!r})
snapshot = build_snapshot([{RECORD!r}], source_mode="fixture", now=now)
route = st.selectbox("Review route", [
    "Global Command Center", "Opportunity Radar", "Comparative Intelligence",
    "Intelligence Archive", "Research & Data Observatory"], key="route")
history = [
    {{"As Of": "2026-12-08T15:00:00Z", "Instrument": "XAGUSD",
      "Directional Score": -2.5, "Direction": "Bearish", "Confidence": 40}},
    {{"As Of": "2026-12-09T15:00:00Z", "Instrument": "XAGUSD",
      "Directional Score": 0, "Direction": "Neutral", "Confidence": 60}},
]
render_destination(route, snapshot, history=history)
"""


def test_archived_readings_rejects_unqualified_times_ambiguity_and_nonfinite_values():
    row = {"Instrument": "XAGUSD", "As Of": "2026-12-09T16:40:00Z", "Directional Score": 0,
           "Direction": "Neutral", "Confidence": 60}
    history = pd.DataFrame([
        row, row,
        {**row, "As Of": "2026-12-09T16:45:00Z", "Directional Score": 1},
        {**row, "As Of": "2026-12-09T11:45:00-05:00", "Directional Score": 2},  # same timestamp, conflicting
        {**row, "As Of": "2026-12-09T17:01:00Z"},
        {**row, "As Of": "2026-12-09T16:55:00"},
        {**row, "As Of": pd.NaT},
        {**row, "As Of": "2026-12-09T16:59:00Z", "Directional Score": "inf"},
        {**row, "As Of": "2026-12-09T16:52:00Z", "Instrument": "GOLD"},
    ])
    result = archived_readings(history, "XAGUSD", as_of=SINCE)
    assert [(point.published_at.minute, point.directional) for point in result] == [(40, 0), (59, None)]
    assert result[1].confidence == 60 and result[1].direction == "Neutral"


def test_radar_obeys_published_flags_but_does_not_alert_from_stale_scores():
    current = build_snapshot([RECORD], now=SINCE, source_mode="live")
    assert _radar_flags(current["XAGUSD"]) == ("Material change", "Contradiction")
    assert _radar_flags(current["GOLD"]) == ()
    stale = build_snapshot([RECORD], now=SINCE + timedelta(days=3), source_mode="live")
    assert _radar_flags(stale["XAGUSD"]) == ()


def test_unknown_destination_is_not_silently_replaced():
    with pytest.raises(ValueError):
        render_destination("Other", {})


def test_textual_instrument_identity_is_html_escaped():
    silver = build_snapshot([], now=SINCE, source_mode="fixture")["XAGUSD"]
    escaped = _instrument_value(replace(silver, instrument={**silver.instrument, "name": '<img src="x">'}))
    assert '<img' not in escaped
    assert "&lt;img" in escaped


def test_all_review_routes_render_and_comparison_preferences_survive_route_changes():
    app = AppTest.from_string(_APP).run()
    assert not app.exception
    assert "Universe readings" in " ".join(node.proto.body for node in app.get("html"))
    app.selectbox(key="route").set_value("Opportunity Radar").run()
    assert not app.exception
    assert "Material change" in " ".join(node.proto.body for node in app.get("html"))
    app.selectbox(key="route").set_value("Comparative Intelligence").run()
    assert not app.exception
    app.multiselect(key="v6_comparison_control").set_value(["USDJPY", "COPPER"]).run()
    app.selectbox(key="route").set_value("Research & Data Observatory").run()
    assert not app.exception
    assert "Research and feed coverage" in " ".join(node.proto.body for node in app.get("html"))
    app.selectbox(key="route").set_value("Comparative Intelligence").run()
    assert app.multiselect(key="v6_comparison_control").value == ["USDJPY", "COPPER"]
    app.selectbox(key="route").set_value("Intelligence Archive").run()
    assert not app.exception
    chart = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert chart["data"][0]["y"] == [-2.5, 0]
    app.selectbox(key="v6_archive_control").set_value("EURUSD").run()
    assert not app.exception and not app.get("plotly_chart")
    assert "No qualified history" in " ".join(node.proto.body for node in app.get("html"))
