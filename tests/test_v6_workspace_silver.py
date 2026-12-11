"""Character 03 Silver presentation is historical, explicit and provider scoped."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from html import unescape
import re

import pytest

from hbe_v6 import workspace_silver as silver
from hbe_v6.snapshot import build_snapshot


def _instrument(symbol="XAGUSD", at=datetime(2026, 12, 11, tzinfo=timezone.utc)):
    return build_snapshot([], source_mode="fixture", now=at)[symbol]


def _text(markup):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", markup)).split())


class StreamlitRecorder:
    def __init__(self, expanded=()):
        self.expanded = set(expanded)
        self.html_output = []
        self.captions = []
        self.errors = []
        self.details = []
        self.json_output = []

    def html(self, markup):
        self.html_output.append(markup)

    def caption(self, text):
        self.captions.append(text)

    def info(self, text):
        self.errors.append(text)

    def expander(self, label, expanded=False, **kwargs):
        assert not expanded
        self.details.append(label)
        context = nullcontext()
        context.open = label in self.expanded
        return context

    def selectbox(self, label, options, index=0, **kwargs):
        return options[index]

    def json(self, data, **kwargs):
        self.json_output.append(data)

    def rendered(self):
        return _text(" ".join(self.html_output + self.captions + self.errors))


def test_approved_projection_renders_pinned_points_and_honest_pending_monthly(monkeypatch):
    st = StreamlitRecorder()
    monkeypatch.setattr(silver, "st", st)
    silver.render_trend(_instrument())
    points = st.rendered()
    assert "Daily trend trail Bullish 177 pts Bearish 166 pts" in points
    assert "Primary holding reference Weekly trend trail Bullish 595 pts Bearish 601 pts" in points
    assert "Monthly trend trail Pending sufficient evidence." in points
    assert "Assumes $0.001/oz per point; broker unverified." in points
    assert "not validated stops" in points and "Not adjusted to current volatility." in points
    assert st.details == ["Supporting Research & Validation"]
    assert "Recovered n" not in points and "75th" not in points and not st.errors
    assert silver.silver_overview(_instrument()) == (
        "Silver historical weekly trail: bullish 595 pts / bearish 601 pts. "
        "Assumed broker-point conversion; not a validated stop.",
    )


def test_supporting_trend_panel_retains_sample_and_replay_details(monkeypatch):
    st = StreamlitRecorder(["Supporting Research & Validation"])
    monkeypatch.setattr(silver, "st", st)
    silver.render_trend(_instrument())
    assert not st.errors
    details = st.rendered()
    assert "Historical continuation anatomy" in details and "P75 year-block interval" in details
    assert "not live probability" in details
    assert "Hypothetical width and activation comparison" in details
    assert "Monthly sensitivity" in details and "Weekly volatility normalization" in details


def test_silver_only_and_no_future_archives(monkeypatch):
    def unexpected():
        raise AssertionError("No Silver loader should run for this instrument")

    st = StreamlitRecorder()
    monkeypatch.setattr(silver, "st", st)
    monkeypatch.setattr(silver, "load_trend_reference", unexpected)
    other = _instrument("GOLD")
    assert silver.silver_overview(other) == ()
    silver.render_trend(other)
    silver.render_historical(other)
    assert not st.html_output and len(st.errors) == 2
    early = _instrument(at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert silver._archives_for(early)[1] == {}


def test_archive_pairs_actual_time_windows_without_pooling_or_future_rows(monkeypatch):
    st = StreamlitRecorder(["Timing, event regimes & retracement distributions"])
    monkeypatch.setattr(silver, "st", st)
    no_lookahead = _instrument(at=datetime(2026, 1, 13, tzinfo=timezone.utc))
    _, archives = silver._archives_for(no_lookahead)
    assert tuple(archives) == ("longM5", "longCoreM5")
    assert silver._timing_overview(archives["longM5"]) == (
        ("Daily high", "London–New York overlap"), ("Daily low", "London–New York overlap"),
        ("Weekly high", "Fri"), ("Weekly low", "Mon"),
    )
    silver.render_historical(no_lookahead)
    observed = st.rendered()
    assert not st.errors and "Cohorts are not pooled." in observed
    assert "historical spot bid" in observed.lower() and "no forward probabilities" in observed
    assert "Historical range after checkpoint" in observed and "Recovered historical retracements" in observed
    assert "No complete event-window observations" in observed


def test_mismatched_artifact_and_unqualified_monthly_fail_closed(monkeypatch):
    approved = deepcopy(silver.load_executive_points())
    monkeypatch.setattr(silver, "load_executive_points", lambda: approved)
    approved["executive"]["rows"][2]["points"]["Bullish"] = 10
    assert not silver.silver_overview(_instrument())
    st = StreamlitRecorder()
    monkeypatch.setattr(silver, "st", st)
    silver.render_trend(_instrument())
    assert st.errors and not st.html_output
    monkeypatch.setattr(silver, "load_executive_points", lambda: _bad())
    assert silver.silver_overview(_instrument()) == ()


def _bad():
    raise ValueError("Hash mismatch: sensitive path must not be reported")


@pytest.mark.parametrize("value", (None, float("nan"), True))
def test_missing_or_invalid_numeric_data_is_not_zero(value):
    assert silver._decimal(value) == "—"
