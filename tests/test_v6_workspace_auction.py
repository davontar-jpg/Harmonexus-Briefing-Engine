"""Render-only auction/authorization coverage. No providers or private bars in tests."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from hbe_v6.snapshot import build_snapshot
from hbe_v6.workspace_auction import (
    Candle,
    CandleSeries,
    candle_figure,
    fixture_candle_series,
    read_private_silver_history,
    summarize_auction,
    validate_series,
)
from silver_candle_store import HISTDATA, connect

UTC = timezone.utc
NOW = datetime(2026, 1, 13, 16, 10, tzinfo=UTC)
CLOSE = NOW - timedelta(minutes=5)
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "v6_intelligence_cases.json"


def _workbook(mode="live", *, now=NOW, amend_auction=None):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))["workbook_overlay"]
    packet = data["runtime"]
    if amend_auction:
        packet["operational_intelligence"]["auction"].update(amend_auction)
    row = {"Runtime ID": packet["runtime_id"], "Payload Chunk": json.dumps(packet), "Chunk Count": 1, "Chunk Index": 1}
    return build_snapshot(data["score_rows"], runtime_rows=[row], now=now, source_mode=mode), packet


def _connected_series():
    bars = (
        Candle(CLOSE - timedelta(minutes=10), CLOSE - timedelta(minutes=5), 29.2, 29.4, 29.0, 29.3),
        Candle(CLOSE - timedelta(minutes=5), CLOSE, 29.3, 29.45, 29.1, 29.18),
    )
    return CandleSeries("XAGUSD", "M5", "biquote", "indicative OTC midpoint", "USD/troy oz", "live", True, bars)


def test_fixture_resolutions_are_real_candlesticks_but_only_in_a_fixture_snapshot():
    universe, _ = _workbook("fixture")
    silver = universe["XAGUSD"]
    offers = fixture_candle_series(silver)
    assert [s.resolution for s in offers] == ["M5", "M15"]
    assert all(validate_series(silver, offer) for offer in offers)
    assert fixture_candle_series(universe["GOLD"]) == ()
    live, _ = _workbook()
    assert fixture_candle_series(live["XAGUSD"]) == ()
    assert not validate_series(live["XAGUSD"], offers[0])
    figure = candle_figure(silver, offers[0])
    assert figure.data[0].type == "candlestick"
    assert "Bar opens (UTC)" == figure.layout.xaxis.title.text
    assert figure.layout.xaxis.rangeslider.visible is False
    assert not figure.layout.shapes
    assert summarize_auction(silver).startswith("Synthetic preview UTC day")


def test_live_overlays_require_the_matching_provider_and_observation():
    readings, _ = _workbook()
    silver = readings["XAGUSD"]
    offer = _connected_series()
    assert validate_series(silver, offer)
    assert not validate_series(silver, replace(offer, private_display_authorized=False))
    assert not validate_series(silver, replace(offer, provider="OANDA"))
    assert not validate_series(silver, replace(offer, unit="percent_yield"))
    assert not validate_series(readings["US10Y"], offer)
    figure = candle_figure(silver, offer, catalysts=(
        {"at": CLOSE - timedelta(minutes=3), "label": "Published release", "status": "scheduled"},
        {"at": CLOSE - timedelta(minutes=4), "label": "Tentative time", "status": "tentative"},
        {"at": CLOSE + timedelta(hours=24), "label": "Upcoming release", "status": "scheduled"},
    ))
    assert len(figure.layout.shapes) == 6  # day bounds, prior day bounds, range and one release
    text = "\n".join(a.text for a in figure.layout.annotations)
    assert "Daily low" in text and "Prior UTC day high" in text and "Scheduled: Published release" in text
    assert "Weekly" not in text and "Tentative" not in text and "Upcoming" not in text
    assert summarize_auction(silver) == "Verified closed-bar UTC day range: 28.970–29.440 USD/oz (width 0.470)."


def test_oanda_broker_trading_date_does_not_imply_a_utc_day_boundary():
    universe, _ = _workbook(amend_auction={
        "provider": "OANDA", "windowBasis": "provider-defined windows",
        "boundary": {"day": NOW.date().isoformat(), "high": 29.1, "low": 28.7},
    })
    connected = replace(_connected_series(), provider="OANDA", basis="spot-referenced midpoint")
    figure = candle_figure(universe["XAGUSD"], connected)
    assert "Prior session high" in [a.text for a in figure.layout.annotations]
    assert not any(shape.type == "rect" for shape in figure.layout.shapes)


@pytest.mark.parametrize("defect", ["future", "bad_ohlc", "inconsistent_close", "overlap", "stale"])
def test_invalid_and_stale_data_do_not_make_live_charts(defect):
    universe, _ = _workbook(now=NOW + timedelta(minutes=35) if defect == "stale" else NOW)
    silver = universe["XAGUSD"]
    offer = _connected_series()
    a, b = offer.candles
    if defect == "future":
        offer = replace(offer, candles=(a, replace(b, opens_at=NOW, closes_at=NOW + timedelta(minutes=5))))
    elif defect == "bad_ohlc":
        offer = replace(offer, candles=(a, replace(b, low=b.high + 0.1)))
    elif defect == "inconsistent_close":
        offer = replace(offer, candles=(a, replace(b, close=29.2)))
    elif defect == "overlap":
        offer = replace(offer, candles=(b, b))
    else:
        assert summarize_auction(silver) is None
    assert not validate_series(silver, offer)
    with pytest.raises(ValueError, match="not qualified"):
        candle_figure(silver, offer)


def test_private_reader_is_read_only_and_withholds_incomplete_intervals(tmp_path):
    path = tmp_path / "private-image-data.sqlite3"
    assert not read_private_silver_history(path, as_of=NOW, private_display_authorized=True)
    assert not path.exists()
    opened = datetime(2026, 1, 9, 0, tzinfo=UTC)
    epoch = int(opened.timestamp())
    db = connect(path)
    with db:
        db.execute("INSERT INTO imports VALUES (?,?,?,?,?,?,?)",
                   (HISTDATA, "a" * 64, "private", opened.isoformat(), 719, epoch, epoch + 719 * 60))
        db.executemany("INSERT INTO candles VALUES (?,?,?,?,?,?,?)", [
            (HISTDATA, 1, epoch + index * 60, 29.2, 29.35, 29.1, 29.25)
            for index in range(720) if index != 4
        ])
        db.execute("INSERT INTO candles VALUES (?,?,?,?,?,?,?)", ("Another archive", 1, epoch + 4 * 60, 28, 29, 27, 28))
    db.close()
    before = path.read_bytes()
    assert read_private_silver_history(path, as_of=NOW) == ()
    accepted = read_private_silver_history(path, as_of=NOW, private_display_authorized=True)
    assert [offer.resolution for offer in accepted] == ["M5", "M15", "H1", "H4"]
    assert all(offer.mode == "archive" and offer.provider == HISTDATA for offer in accepted)
    assert accepted[0].candles[0].opens_at == opened + timedelta(minutes=5)
    assert accepted[-1].candles[0].opens_at == opened + timedelta(hours=4)
    assert len(accepted[-1].candles) == 2
    readings, _ = _workbook()
    assert validate_series(readings["XAGUSD"], accepted[0])
    assert not candle_figure(readings["XAGUSD"], accepted[0]).layout.shapes
    assert path.read_bytes() == before


def test_render_without_candles_keeps_verified_range_and_rejects_stale_shadow_payload():
    from streamlit.testing.v1 import AppTest

    def app():
        from datetime import datetime

        from hbe_v6.snapshot import build_snapshot
        from hbe_v6.workspace_auction import render_auction
        import json
        from pathlib import Path

        fixture = json.loads(Path("tests/fixtures/v6_intelligence_cases.json").read_text(encoding="utf-8"))
        runtime = fixture["workbook_overlay"]["runtime"]
        runtime["operational_intelligence"]["shadow"] = {
            "gauges": [
                "COPX · Industrial participation · supportive in shadow context (2026-01-13).",
                "TAN · Stale prior sample · challenging in shadow context (2026-01-01).",
            ]
        }
        runtime["operational_intelligence"]["health"] = [
            {"key": "US2Y", "observation": "2026-01-12", "state": "published_daily"},
        ]
        rows = [{"Runtime ID": runtime["runtime_id"], "Payload Chunk": json.dumps(runtime),
                 "Chunk Count": 1, "Chunk Index": 1}]
        snapshot = build_snapshot([], now=datetime.fromisoformat(fixture["as_of"]), source_mode="live", runtime_rows=rows)
        render_auction(snapshot["XAGUSD"], runtime=runtime)

    tested = AppTest.from_function(app).run()
    body = " ".join(node.proto.body for node in tested.get("html"))
    assert not tested.exception
    assert not tested.get("plotly_chart")
    assert "No authorized raw OHLC series is connected" in body
    assert "Observed UTC day range" in body and "Prior UTC day" in body
    assert "Silver context gauges · shadow only" in body and "Industrial participation" in body
    assert "Stale prior sample" not in body and "Published source health" in body
