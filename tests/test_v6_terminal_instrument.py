"""Coverage for the canonical evidence presentation, without any live reads."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from hbe_v6.contracts import FACETS, Evidence, EvidenceStatus, InstrumentIntelligence, Provenance
from hbe_v6.registry import load_registry
from hbe_v6.terminal_instrument import instrument_markup


NOW = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)
CLOSE = NOW - timedelta(minutes=5)
PROVENANCE = (Provenance("Test fixture", "Canonical test rows"),)


def _reading(status, value, *, at=None, reason=None):
    return Evidence(status, value, provenance=PROVENANCE, observed_at=at, published_at=NOW, reason=reason)


def _packet(symbol="XAGUSD", mode="live", **readings):
    absent = Evidence(EvidenceStatus.UNAVAILABLE, reason="not_available_in_current_sources")
    return InstrumentIntelligence(load_registry()[symbol].to_dict(),
                                  {name: readings.get(name, absent) for name in FACETS},
                                  NOW, mode)


class _Elements(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.content = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        self.content.append((tag, dict(attrs)))


def test_price_range_labels_distinguish_current_and_preview():
    for mode, status, name in [
        ("live", EvidenceStatus.OBSERVED, "Observed daily range"),
        ("fixture", EvidenceStatus.MODELED, "Preview daily range"),
    ]:
        markup = instrument_markup(_packet(
            mode=mode, price_observation=_reading(status, {"price": 29.157, "unit": "USD/troy oz"}, at=CLOSE),
            extreme_intelligence=_reading(status, {"daily": {"high": {"value": 30}, "low": {"value": 28}}}, at=CLOSE),
        ))
        assert ("Verified observation" in markup) == (mode == "live")
        assert "29.157" in markup and name in markup
        svg, = [attrs for tag, attrs in _Elements(markup).content if tag == "svg"]
        assert svg["role"] == "img" and "low 28.00, midpoint 29.157, high 30.00" in svg["aria-label"]


def test_range_requires_matching_observation_time_and_bounds():
    observed = EvidenceStatus.OBSERVED
    price = _reading(observed, {"price": 31}, at=CLOSE)
    outside = _reading(observed, {"daily": {"high": {"value": 30}, "low": {"value": 29}}}, at=CLOSE)
    old_extremes = replace(outside, observed_at=CLOSE - timedelta(minutes=10))
    for extremes in (outside, old_extremes):
        markup = instrument_markup(_packet(price_observation=price, extreme_intelligence=extremes))
        assert "<svg" not in markup
        assert "No aligned daily range and midpoint to chart." in markup


def test_unavailable_and_stale_reasons_are_visible_without_faked_neutral():
    failure = Evidence(EvidenceStatus.UNAVAILABLE, reason="Candle provider rate limited the request.")
    stale = _reading(EvidenceStatus.STALE, {"signed_calibrated": -5}, reason="Score snapshot is old.")
    for symbol in load_registry():
        markup = instrument_markup(_packet(symbol, price_observation=failure, directional_score=stale))
        assert symbol in markup and "Candle provider rate limited the request." in markup
        assert "Stale" in markup and "-5.0 / 10" in markup and "+0.0 / 10" not in markup
        assert "Verified observation" not in markup
        assert ("Flagship" in markup) == (symbol == "XAGUSD")


def test_executive_and_driver_text_is_html_escaped_and_keyboard_reachable():
    text = '<img src=x onerror="alert(1)">'
    modeled = EvidenceStatus.MODELED
    snapshot = _packet(executive_assessment=_reading(modeled, {"assessment": text}),
                       primary_drivers=_reading(modeled, [{"factor": text, "contribution": 0.2}]),
                       intermarket_relationships=_reading(modeled, {"relationship": "Bearer testcredential.notsecret"}))
    markup = instrument_markup(snapshot)
    elements = _Elements(markup).content
    assert "&lt;img" in markup and not any(tag == "img" for tag, _ in elements)
    assert "Bearer [REDACTED]" in markup and "testcredential.notsecret" not in markup
    assert any(tag == "summary" for tag, _ in elements)
    assert any(attrs.get("tabindex") == "0" and attrs.get("aria-label") == "Principal drivers"
               for _, attrs in elements)
