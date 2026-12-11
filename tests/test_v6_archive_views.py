from datetime import date
import json

from streamlit.testing.v1 import AppTest


_APP = """
import streamlit as st
from datetime import datetime
from hbe_v6.archive_intelligence import ArchiveAttachments, ArchiveEvent, ArchiveKind, build_archive
from hbe_v6.archive_views import render_indexed_archive, render_instrument_timeline
from hbe_v6.snapshot import build_snapshot

at = datetime.fromisoformat("2026-12-11T14:21:00+00:00")
older = "2026-12-05T14:00:00+00:00"
current = "2026-12-11T12:00:00+00:00"
next_event = "2026-12-15T16:00:00+00:00"
history = [
    {"Instrument":"XAGUSD", "As Of":older, "Direction":"Bearish", "Directional Score":-2.5,
     "Strength":6, "Confidence":40, "Regime":"Bearish", "Material Change":False},
    {"Instrument":"XAGUSD", "As Of":current, "Direction":"Neutral", "Directional Score":0,
     "Strength":3, "Confidence":60, "Regime":"Fragmented", "Material Change":True},
]
event = ArchiveEvent("Policy vote", datetime.fromisoformat(next_event), datetime.fromisoformat(current))
index = build_archive(history, as_of=at, kind=ArchiveKind.FIXTURE, evidence=(
    ArchiveAttachments("XAGUSD", datetime.fromisoformat(current), datetime.fromisoformat(current), events=(event,)),
))
snapshot = build_snapshot([], source_mode="fixture", now=at)
if st.checkbox("Instrument timeline only"):
    render_instrument_timeline(index, "XAGUSD")
else:
    render_indexed_archive(snapshot, index=index, active_id="XAGUSD")
"""


def _html(app):
    return "\n".join(node.proto.body for node in app.get("html"))


def test_archive_routes_keep_gaps_and_show_explicit_as_of_record_fields():
    app = AppTest.from_string(_APP).run()
    assert not app.exception
    assert "Intelligence Archive" in _html(app) and "Synthetic fixture" in _html(app)
    assert "Explicitly linked catalysts" in _html(app) and "Policy vote" in _html(app)
    assert "2026-12-11T12:00:00Z" in _html(app)
    chart = json.loads(app.get("plotly_chart")[0].proto.spec)
    assert chart["data"][0]["y"] == [-2.5, None, 0]  # no connection over a six-day gap
    assert not chart["data"][0]["connectgaps"]
    assert "Download historical snapshot" in app.get("download_button")[0].proto.label


def test_archive_filters_by_linked_event_and_labels_periods_and_instruments_without_history():
    app = AppTest.from_string(_APP).run()
    app.text_input(key="v6_archive_event").set_value("policy").run()
    assert not app.exception and "1 qualifying archive publication" in " ".join(node.value for node in app.caption)
    assert not app.get("plotly_chart")
    app.date_input(key="v6_archive_from").set_value(date(2026, 12, 1)).run()
    app.date_input(key="v6_archive_to").set_value(date(2026, 12, 2)).run()
    assert not app.exception and "No qualified history" in _html(app)
    app.selectbox(key="v6_archive_control").set_value("GOLD").run()
    assert not app.exception and "No qualified history" in _html(app)


def test_instrument_expander_distinguishes_thesis_gaps_from_changes():
    app = AppTest.from_string(_APP).run()
    app.checkbox[0].set_value(True).run()
    assert not app.exception
    html = _html(app)
    assert "Recorded thesis evolution" in html
    assert "continuity is not established" in html
    assert "Material change flagged" in html
