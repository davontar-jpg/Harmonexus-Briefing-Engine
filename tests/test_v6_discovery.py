from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json

from streamlit.testing.v1 import AppTest

from hbe_v6.discovery_command import decode_command_publication, yield_curve
from hbe_v6.discovery_compare import comparison_pairs, comparison_reading, treasury_change_pairs
from hbe_v6.discovery_radar import discover_radar
from hbe_v6.snapshot import build_snapshot
from hbe_v6.terminal_navigation import owner_priorities
from hbe_v6.workspace_macro import IntermarketReading, PublishedReading, WorkspaceMacro, build_workspace_macro


PUBLISHED = datetime(2026, 12, 11, 17, tzinfo=timezone.utc)
GENERATED = PUBLISHED + timedelta(minutes=5)
AS_OF = GENERATED + timedelta(minutes=5)
DIVIDER = "━━━━━━━━━━━━━━━━━━━━"


def score(symbol, direction="Bullish", strength=6, at=PUBLISHED, **extra):
    return {
        "As Of": at.isoformat(), "Instrument": symbol, "Direction": direction, "Strength": strength,
        "Confidence": 72, "Evidence Status": "STRONG", "Regime": direction, "Regime Age (Trading Days)": 5,
        **extra,
    }


def packet():
    sections = (
        "MARKET REGIME\nOld layout regime that is not the shared V2 field",
        "CROSS-ASSET CONSENSUS\nMetals aligned",
        "CONSENSUS STRENGTH\nOverall Agreement: 80%\nMarket Regime: Fragmented\nParticipation: Mixed",
        "PRIMARY MARKET DRIVER\nU.S. real yields",
        "CAPITAL ROTATION WATCH\nCurrent Rotation:\nEquities → USD",
        "CONTRADICTIONS:\n- Positioning diverges from trend",
        "PRIORITY INSTRUMENTS:\n1. US10Y - Bearish −7.2/10 - evidence\n2. GOLD - Bullish +6.0/10\n3. XAGUSD - Bullish +4.0/10",
        "CHIEF INVESTMENT OFFICER SUMMARY\nDo not present this legacy paragraph as the delivered V2 assessment.",
    )
    return {"runtime_id": "HEL-035:discovery-test", "runtime_version": "HEL-035.runtime.1.0.0",
            "generated_at": GENERATED.isoformat(), "target_instrument": "XAGUSD",
            "integration": {"target_instrument": "XAGUSD",
                            "long_briefing": DIVIDER + "\n" + ("\n" + DIVIDER + "\n").join(sections)}}


def current(*, moment=AS_OF, source="live", rows=None, runtime=None):
    runtime = runtime or packet()
    rowlist = [score("XAGUSD", strength=4), score("GOLD"), score("US10Y", "Bearish", 7.2)] if rows is None else rows
    transport = [{"Runtime ID": runtime["runtime_id"], "Chunk Count": 1, "Chunk Index": 1,
                  "Payload Chunk": json.dumps(runtime)}]
    return build_snapshot(rowlist, now=moment, source_mode=source, runtime_rows=transport)


def test_command_uses_qualified_shared_publication_and_never_the_legacy_cio():
    runtime = packet()
    snapshot = current(runtime=runtime)
    result = decode_command_publication(snapshot, runtime)
    assert result is not None
    assert (result.regime, result.participation, result.agreement) == ("Fragmented", "Mixed", "80%")
    assert (result.driver, result.rotation) == ("U.S. real yields", "Equities → USD")
    assert result.contradictions == ("Positioning diverges from trend",)
    assert result.priorities == ("US10Y", "GOLD", "XAGUSD")
    assert not result.cio
    assessment = {"schema": "harmonexus.executive-v2.operator.v1", "formatter": "Executive Briefing V2",
                  "runtime_id": runtime["runtime_id"], "published_at": GENERATED.isoformat(),
                  "score_published_at": PUBLISHED.isoformat(), "cio_assessment": "Qualified V2 assessment"}
    assert decode_command_publication(snapshot, {**runtime, "executive_v2_public": assessment}).cio == "Qualified V2 assessment"
    assessment["score_published_at"] = GENERATED.isoformat()
    assert not decode_command_publication(snapshot, {**runtime, "executive_v2_public": assessment}).cio


def test_command_rejects_mixed_scoring_clocks_wrong_priority_and_repeated_sections():
    runtime = packet()
    briefing = runtime["integration"]["long_briefing"]
    for text in (briefing.replace("−7.2", "−6.7"), briefing + f"\n{DIVIDER}\nCONSENSUS STRENGTH\nOverall Agreement: 40%"):
        changed = {**runtime, "integration": {**runtime["integration"], "long_briefing": text}}
        assert decode_command_publication(current(runtime=changed), changed) is None
    assert decode_command_publication(current(moment=AS_OF + timedelta(hours=13)), runtime) is None
    assert decode_command_publication(current(source="fixture"), runtime) is None
    rows = [score("XAGUSD", strength=4), score("GOLD", at=PUBLISHED - timedelta(minutes=3)), score("US10Y", "Bearish", 7.2)]
    assert decode_command_publication(current(rows=rows), runtime) is None


def test_curve_only_compares_matched_official_yields_and_labels_staleness():
    day = date(2026, 12, 10)
    short = PublishedReading(3.6, day, "published_daily", "DGS2", "U.S. 2Y", "%", "FRED")
    long = PublishedReading(4.01, day, "publication_delay", "DGS10", "U.S. 10Y", "%", "FRED")
    inputs = {"US2Y": short, "US10Y": long}
    assert yield_curve(inputs) == (41, day, "publication delay")
    assert yield_curve({**inputs, "US10Y": replace(long, state="stale")}) == (41, day, "stale")
    for mismatch in (replace(long, observed_on=day - timedelta(days=1)), replace(long, unit="bps"),
                     replace(long, source="Modeled")):
        assert yield_curve({**inputs, "US10Y": mismatch}) is None


def test_radar_sorts_only_existing_conviction_and_pins_are_independent():
    raw = [score("XAGUSD", strength=4), score("GOLD"), score("US10Y", "Bearish", 7.2),
           score("COPPER", at=PUBLISHED - timedelta(days=4)),
           score("PLATINUM", "Neutral", 1, Confidence=0, **{"Evidence Status": "INSUFFICIENT EVIDENCE"})]
    snapshot = current(rows=raw)
    frames = {"Instrument_Scores": raw}
    rows = discover_radar(snapshot, frames=frames)
    assert tuple(r.symbol for r in rows[:3]) == ("US10Y", "GOLD", "XAGUSD")
    assert len(rows) == 19 and not next(r for r in rows if r.symbol == "COPPER").qualified_score
    assert next(r for r in rows if r.symbol == "PLATINUM").conviction is None
    assert owner_priorities(("GOLD", "XAGUSD", "GOLD", "NOT_REGISTERED")) == ("XAGUSD", "GOLD")
    assert discover_radar(snapshot, frames=frames, priorities=("GOLD",))[0].symbol == "US10Y"
    assert {r.symbol for r in discover_radar(snapshot, frames=frames, priorities=("GOLD",),
                                             mode="Owner priorities")} == {"XAGUSD", "GOLD"}
    assert {r.symbol for r in discover_radar(snapshot, frames=frames, mode="Strong directional instruments")} == {
        "XAGUSD", "GOLD", "US10Y"}


def test_radar_distinguishes_dated_matched_flip_from_strength_and_seasonal_context():
    silver = score("XAGUSD", **{"Prior Direction": "Bearish", "Prior Strength": 5, "Score Change": 1,
                               "Material Change": True, "Seasonal Watch": {
                                   "instrument": "XAGUSD", "kind": "volatility", "status": "WATCH",
                                   "sampleSize": 12, "limitedSample": False}})
    gold = score("GOLD", **{"Prior Direction": "Bullish", "Score Change": -2, "Material Change": True})
    past = PUBLISHED - timedelta(days=1)
    previous = score("XAGUSD", "Bearish", 5, at=past)
    frames = {"Instrument_Scores": [silver, gold]}
    snapshot = current(rows=[silver, gold])
    assert [r.symbol for r in discover_radar(snapshot, frames=frames, history=[previous],
                                           mode="Emerging directional changes")] == ["XAGUSD"]
    for wrong in ([], [score("XAGUSD", "Bearish", 6, at=past)], [previous, score("XAGUSD", at=past)]):
        assert not discover_radar(snapshot, frames=frames, history=wrong, mode="Emerging directional changes")
    assert [r.symbol for r in discover_radar(snapshot, frames=frames, history=[previous],
                                           mode="Deteriorating conviction")] == ["GOLD"]
    assert not discover_radar(snapshot, frames=frames, history=[previous], mode="Improving conviction")
    assert [r.symbol for r in discover_radar(snapshot, frames=frames,
                                           mode="Potential expansion environments")] == ["XAGUSD"]


def test_comparison_separates_model_agreement_lag_and_market_return_evidence():
    snapshot = current()
    silver, gold, rate = (snapshot[symbol] for symbol in ("XAGUSD", "GOLD", "US10Y"))
    history = IntermarketReading("GOLD", "Gold", "Bullish", "modeled", PUBLISHED, "metals", "",
                                 .58, 120, 2, PUBLISHED.date())
    macro = WorkspaceMacro("XAGUSD", "live", None, (), (), None, (history,), (), "unavailable", "", None, None)
    pairs = comparison_pairs((silver, gold, rate), macros={"XAGUSD": macro})
    assert "Same model direction" in pairs[0].alignment
    assert pairs[0].published_score_r == .58 and pairs[0].published_score_n == 120
    assert "XAGUSD led GOLD by 2 synchronized score" in pairs[0].published_lead
    assert pairs[0].research_corr is None and "No compatible" in pairs[0].research_relative
    assert "Opposing model directions" in pairs[1].alignment
    shifted = current(rows=[score("GOLD", at=PUBLISHED - timedelta(minutes=1))])["GOLD"]
    assert "No simultaneous" in comparison_pairs((silver, shifted))[0].alignment
    assert "No aligned closed-bar range" in comparison_reading(gold).qualified_range
    assert "No qualified instrument-specific trial" in comparison_reading(gold).trend


def test_discovery_uses_qualified_in_window_catalysts_even_near_end_of_coverage():
    runtime = packet()
    runtime["operational_intelligence"] = {
        "schema": "harmonexus.operational-auction.v1", "asOf": GENERATED.isoformat(),
        "calendar": {"verifiedOn": "2026-12-10", "through": "2026-12-31", "nextReview": "2026-12-29",
                     "status": "covered", "events": [
                         {"kind": "cpi", "label": "Synthetic CPI", "channel": "USD rates",
                          "day": "2026-12-15", "time": "08:30", "status": "tentative"},
                         {"kind": "payrolls", "label": "Synthetic payrolls", "channel": "USD rates",
                          "day": "2026-12-16", "time": "08:30", "status": "scheduled"},
                     ]}}
    snapshot = current(runtime=runtime)
    rows = discover_radar(snapshot, runtime=runtime, mode="Upcoming catalysts")
    gold, = (r for r in rows if r.symbol == "GOLD")
    assert gold.calendar_state == "coverage_ending" and gold.next_catalyst.label == "Synthetic payrolls"
    macro = build_workspace_macro(snapshot["GOLD"], snapshot, runtime=runtime)
    displayed = comparison_reading(snapshot["GOLD"], macro=macro).catalysts
    assert "Synthetic payrolls" in displayed and "Synthetic CPI" not in displayed


def test_treasury_correlation_uses_paired_bp_changes_excludes_current_day_and_conflicts():
    snapshot = current()
    items = [snapshot["US2Y"], snapshot["US10Y"]]
    start = date(2026, 9, 15)
    rows = []
    for i in range(88):
        day = start + timedelta(days=i)
        if day.weekday() < 5:
            rows.append({"Source": "FRED", "Date": day.isoformat(),
                         "US2Y": str(3.55 + (i % 8)/100), "US10Y": str(4.1 + (i % 8)/100 * 2)})
    conflict_index = 10
    rows.append({**rows[conflict_index], "US2Y": "3.19"})
    result, = treasury_change_pairs(items, {"FRED_Raw": rows})
    assert result.association.n == len(rows) - 5  # two conflicted intervals, one current day
    assert result.association.correlation == 1
    assert result.latest_date == date(2026, 12, 10)
    assert result.latest_relative_bp == -1
    assert treasury_change_pairs(items, {"FRED_Raw": rows[:10]}) == ()
    fake = current(source="fixture")
    assert treasury_change_pairs([fake["US2Y"], fake["US10Y"]], {"FRED_Raw": rows}) == ()


def test_discovery_ui_exposes_canonical_links_and_in_session_open():
    app = AppTest.from_string("""
import streamlit as st
from datetime import datetime
from hbe_v6.discovery_radar import render_opportunity_radar
from hbe_v6.snapshot import build_snapshot
def open_instrument(symbol):
    st.session_state['opened'] = symbol
s = build_snapshot([], now=datetime.fromisoformat('2026-12-11T17:00:00+00:00'), source_mode='fixture')
render_opportunity_radar(s, priorities=('GOLD',), on_open=open_instrument)
""").run()
    assert not app.exception
    tables = " ".join(node.proto.body for node in app.get("html"))
    assert tables.count("view=instrument&amp;instrument=") >= 19
    app.selectbox(key="v6_radar_mode").set_value("Owner priorities").run()
    assert set(app.selectbox(key="v6_radar_open").options) == {"XAGUSD", "GOLD"}
    app.selectbox(key="v6_radar_open").set_value("GOLD").run()
    app.button(key="v6_radar_open_button").click().run()
    assert not app.exception and app.session_state["opened"] == "GOLD"
