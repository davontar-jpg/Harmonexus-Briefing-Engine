from copy import deepcopy
from datetime import date, datetime, timezone
import json

import pandas as pd

from hbe_v6.snapshot import build_snapshot
from hbe_v6.workspace_macro import (
    build_workspace_macro,
    calendar_html,
    calendar_markers,
    intermarket_html,
    macro_html,
    summarize_macro,
)


NOW = datetime(2026, 12, 11, 17, 30, tzinfo=timezone.utc)
SYMBOLS = ("XAGUSD", "GOLD", "COPPER", "DXY", "USDJPY", "NAS100", "US30Y")


def snapshot(mode="live", stale_symbol=None):
    rows = [{
        "Instrument": symbol, "Direction": "Bearish" if symbol == "DXY" else "Bullish", "Strength": 7.2,
        "Confidence": 63, "Directional Score": -4.3 if symbol == "DXY" else 4.3,
        "As Of": "2026-12-01T13:00:00Z" if symbol == stale_symbol else "2026-12-11T13:00:00Z",
    } for symbol in SYMBOLS]
    return build_snapshot(rows, now=NOW, source_mode=mode)


def catalyst(kind, day, clock="08:30", label="Release", status="scheduled"):
    return dict(kind=kind, day=day, time=clock, label=label, channel="U.S. policy and Treasury rates", status=status)


def runtime():
    return {
        "runtime_version": "HEL-035.runtime.1.0.0",
        "target_instrument": "XAGUSD",
        "operational_intelligence": {
            "schema": "harmonexus.operational-auction.v1", "asOf": "2026-12-11T15:00:00Z",
            "calendar": {
                "status": "covered", "verifiedOn": "2026-11-24",
                "through": "2027-12-31", "nextReview": "2027-01-08",
                "events": [
                    catalyst("cpi", "2026-12-11", label="Already released"),
                    catalyst("payrolls", "2026-12-15", label="Payrolls"),
                    catalyst("cpi", "2026-12-18", label="CPI"),
                    catalyst("fomc27", "2026-12-20", "14:00", "FOMC", "tentative"),
                    catalyst("bea26", "2026-12-23", label="PCE & GDP"),
                    catalyst("payrolls", "2026-12-28", label="Out of scope"),
                    catalyst("cpi", "2026-12-22", "25:00", "Bad time"),
                    catalyst("other", "2026-12-21", label="Not an approved family"),
                ],
                "closures": [{"day": "2026-12-24", "kind": "early close", "label": "NYSE equities close at 13:00 ET"}],
            },
            "monetary": {
                "US2Y": {"value": 3.73, "date": "2026-12-10", "state": "current_verified_observation"},
                "REAL10Y": {"value": 1.65, "date": "2026-12-10", "state": "current_verified_observation"},
            },
        },
    }


def relationship_packet(left="DXY", right="XAGUSD", correlation=-.61):
    return {
        "macroConsensus": {
            "scope": "Conditional alignment of derived directional scores; overlapping relationships are not independent live confirmations.",
            "relationships": [{"left": left, "right": right, "leftValue": -.41, "rightValue": .42, "status": "CONFIRMED"}],
        },
        "leadLag": {
            "historySource": "Score_History; aggregate Lead_Lag statistics are not synchronized observations",
            "lagUnit": "synchronized observations",
            "relationships": [{"leader": "DXY", "follower": "XAGUSD", "correlation": correlation,
                               "sampleSize": 64, "lagDays": 2, "confidenceScore": 59}],
        },
    }


def test_treasury_reading_only_official_source_and_independent_daily_freshness():
    original = snapshot()
    raw = pd.DataFrame([
        {"Source": "FRED", "Date": "12/8/2026", "US30Y": "4.31", "US5Y": "3.30"},
        {"Source": "FRED", "Date": "12/10/2026", "US30Y": "4.29", "US5Y": ""},
        {"Source": "Unknown", "Date": "12/11/2026", "US30Y": "19.51"},
        {"Source": "FRED", "Date": "12/30/2026", "US30Y": "87.27"},
    ])
    frames = {"FRED_Raw": raw}
    ctx = build_workspace_macro(original["US30Y"], original, frames=frames, runtime=runtime())
    assert ctx.market_reading.display == "4.29%"
    assert ctx.market_reading.unit == "%" and ctx.market_reading.series == "DGS30"
    assert ctx.market_reading.observed_on == date(2026, 12, 10)
    assert ctx.market_reading.state == "published_daily"
    assert abs(ctx.market_reading.delta + .02) < 1e-9
    assert "4.29%" in macro_html(ctx) and "19.51" not in macro_html(ctx)
    assert "Treasury 30Y" not in " ".join(summarize_macro(ctx))  # already appears as the instrument reading
    assert original["US30Y"].evidence["price_observation"].value is None
    five = build_workspace_macro(original["US5Y"], original, frames=frames)
    assert five.market_reading.state == "stale"
    dxy = build_workspace_macro(original["DXY"], original, frames=frames, runtime=runtime())
    assert dxy.market_reading is None and "not a spot quotation" in macro_html(dxy)
    assert "3.73%" in macro_html(dxy)


def test_disagreeing_latest_official_reading_is_withheld_without_backfill():
    items = snapshot()
    feed = {"FRED_Raw": [
        {"Source": "FRED", "Date": "2026-12-09", "US2Y": 3.71},
        {"Source": "FRED", "Date": "2026-12-10", "US2Y": 3.77},
    ]}
    ctx = build_workspace_macro(items["US2Y"], items, runtime=runtime(), frames=feed)
    assert ctx.market_reading is None
    assert "3.71" not in macro_html(ctx)


def test_calendar_filters_release_families_dated_past_events_and_tentative_markers():
    items = snapshot()
    source = runtime()
    original = deepcopy(source)
    gold = build_workspace_macro(items["GOLD"], items, runtime=source)
    assert [event.label for event in gold.calendar] == ["Payrolls", "CPI", "FOMC", "PCE & GDP"]
    assert gold.calendar[1].at.utcoffset().total_seconds() == -5 * 3600
    assert [row.label for row in calendar_markers(gold)] == ["Payrolls", "CPI", "PCE & GDP"]
    assert "PCE &amp; GDP" in calendar_html(gold)
    assert "tentative" in calendar_html(gold).lower()
    assert "Already released" not in calendar_html(gold)
    copper = build_workspace_macro(items["COPPER"], items, runtime=source)
    assert [event.label for event in copper.calendar] == ["FOMC", "PCE & GDP"]
    cross = build_workspace_macro(items["EURJPY"], items, runtime=source)
    assert [event.label for event in cross.calendar] == ["FOMC"]
    equity = build_workspace_macro(items["NAS100"], items, runtime=source)
    assert equity.calendar[-1].clock_et == "13:00 ET"
    assert "Cash equity hours only" in calendar_html(equity)
    assert source == original


def test_expired_catalog_is_not_reused_and_fixture_has_no_operational_markers():
    items = snapshot("fixture")
    ctx = build_workspace_macro(items["XAGUSD"], items, runtime=runtime())
    assert ctx.calendar and not calendar_markers(ctx)
    assert "Fixture input" in " ".join(summarize_macro(ctx))
    old = runtime()
    old["operational_intelligence"]["asOf"] = "2026-11-06T17:00:00Z"
    old["operational_intelligence"]["calendar"]["verifiedOn"] = "2026-10-25"
    result = build_workspace_macro(items["XAGUSD"], items, runtime=old)
    assert result.calendar_state == "expired" and not result.calendar
    assert "do not assume" in calendar_html(result)


def test_intermarket_keeps_published_score_history_distinct_from_current_observation():
    items = snapshot()
    source = {"Relationship_Cache": [{"Timestamp": "2026-12-11T14:00:00Z",
                                      "Payload JSON": json.dumps(relationship_packet(right="XAGUSD/GOLD/PLATINUM"))}]}
    result = build_workspace_macro(items["XAGUSD"], items, frames=source)
    dxy = next(row for row in result.relations if row.instrument == "DXY")
    assert dxy.direction == "Bearish" and dxy.historical_r == -.61 and dxy.historical_lag == -2
    assert "Not established" in dxy.thesis_read  # cohort data never certifies Silver alone
    assert "not establish causation" in intermarket_html(result)
    assert "r -0.61 · n 64" in intermarket_html(result)
    source["Relationship_Cache"][0]["Payload JSON"] = json.dumps(relationship_packet())
    exact = build_workspace_macro(items["XAGUSD"], items, frames=source)
    assert "not independent market confirmation" in exact.relations[0].thesis_read
    stale = snapshot(stale_symbol="DXY")
    scoped = build_workspace_macro(stale["XAGUSD"], stale, frames=source)
    assert scoped.relations[0].direction is None and "Stale" in scoped.relations[0].status
    assert "Not established" in scoped.relations[0].thesis_read


def test_positioning_enforces_registry_proxy_and_does_not_perpetuate_missing_as_zero():
    items = snapshot()
    frames = {"CFTC_Raw": [
        {"Instrument": "XAGUSD", "Report Date": "2026-12-08T00:00:00.000", "Report Type": "legacy",
         "Market": "SILVER - COMMODITY EXCHANGE INC.", "Open Interest": "143200",
         "Commercial Long": "0", "Commercial Short": "32300"},
        {"Instrument": "XAGUSD", "Report Date": "2026-12-11", "Report Type": "tff",
         "Market": "Wrong market", "Open Interest": 230},
    ]}
    ctx = build_workspace_macro(items["XAGUSD"], items, frames=frames)
    assert ctx.positioning.open_interest == 143200 and ctx.positioning.reported_category_net is None
    assert "143,200" in macro_html(ctx) and "Commercial net" not in macro_html(ctx)
    assert "Registered CFTC futures proxy" in macro_html(ctx)
