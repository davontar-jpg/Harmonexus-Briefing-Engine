from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json

from streamlit.testing.v1 import AppTest

from hbe_v6.acquisition_publication import load_market_references
from hbe_v6.archive_intelligence import ArchiveAttachments, ArchiveEvent, ArchiveKind, build_archive
from hbe_v6.contracts import Evidence, EvidenceStatus, Provenance
from hbe_v6.discovery_command import _weekly_briefing_section, weekly_briefing_preview
from hbe_v6.intelligence_exports import (
    export_comparison, export_global, export_historical, export_instrument, export_reference,
)
from hbe_v6.snapshot import build_snapshot


SCORED_AT = datetime(2026, 12, 11, 17, 5, 4, 63000, tzinfo=timezone.utc)
PUBLISHED_AT = SCORED_AT + timedelta(minutes=2)
NOW = PUBLISHED_AT + timedelta(minutes=3)
_DIVIDER = "━━━━━━━━━━━━━━━━━━━━"


def _score(symbol, strength, direction="Bullish", **extra):
    return {
        "As Of": SCORED_AT.isoformat(), "Instrument": symbol, "Direction": direction,
        "Strength": strength, "Confidence": 72, "Evidence Status": "STRONG", "Regime": direction,
        "Regime Age (Trading Days)": 5, **extra,
    }


def _runtime():
    sections = (
        "MARKET REGIME\nIgnored legacy regime",
        "CROSS-ASSET CONSENSUS\nMetals aligned",
        "CONSENSUS STRENGTH\nOverall Agreement: 80%\nMarket Regime: Fragmented\nParticipation: Mixed",
        "PRIMARY MARKET DRIVER\nU.S. real yields",
        "CAPITAL ROTATION WATCH\nCurrent Rotation:\nEquities → USD",
        "CONTRADICTIONS:\n- Positioning diverges from trend",
        "PRIORITY INSTRUMENTS:\n1. US10Y - Bearish −7.2/10\n2. GOLD - Bullish +6.0/10\n3. XAGUSD - Bullish +4.0/10",
        "CHIEF INVESTMENT OFFICER SUMMARY\nsentinel legacy CIO; do not export",
    )
    return {
        "runtime_id": "HEL-035:export-test", "runtime_version": "HEL-035.runtime.1.0.0",
        "generated_at": PUBLISHED_AT.isoformat(), "target_instrument": "XAGUSD",
        "integration": {"target_instrument": "XAGUSD", "long_briefing": _DIVIDER + "\n" +
                        ("\n" + _DIVIDER + "\n").join(sections)},
    }


def _snapshot(runtime=None, *, mode="live", now=NOW, rows=None):
    runtime = runtime or _runtime()
    rows = rows if rows is not None else [_score("XAGUSD", 4), _score("GOLD", 6), _score("US10Y", 7.2, "Bearish")]
    transport = [{"Runtime ID": runtime["runtime_id"], "Chunk Count": 1, "Chunk Index": 1,
                  "Payload Chunk": json.dumps(runtime)}]
    return build_snapshot(rows, now=now, source_mode=mode, runtime_rows=transport)


def test_instrument_export_is_deterministic_and_retains_exact_canonical_publication_clock():
    silver = _snapshot()["XAGUSD"]
    report = export_instrument(silver)
    assert report == export_instrument(silver)
    assert report.filename == "harmonexus-xagusd-20261211.md"
    assert report.mime.startswith("text/markdown")
    assert report.text.startswith("# Harmonexus Market Intelligence\n")
    assert "**Calibrated bias:** +4.0/10" in report.text
    assert "**Confidence:** 72%" in report.text
    assert "**Regime / age:** Bullish · 5 trading days" in report.text
    assert "**Exact score publication (UTC):** 2026-12-11T17:05:04.063000Z" in report.text


def test_no_raw_prices_engine_reasons_or_private_paths_in_instrument_export():
    silver = _snapshot()["XAGUSD"]
    provenance = (Provenance("Private browser history", "C:/Users/Owner/private-input/archive.json"),)
    evidence = dict(silver.evidence)
    evidence["price_observation"] = Evidence(EvidenceStatus.OBSERVED, {"level": 9178.543}, SCORED_AT, provenance)
    evidence["executive_assessment"] = Evidence(EvidenceStatus.MODELED, "sentinel executive private draft", provenance=provenance)
    evidence["primary_drivers"] = Evidence(EvidenceStatus.MODELED,
                                           [{"factor": "C:/Users/Owner/private-input/sentinel.csv", "value": 8917.01}],
                                           published_at=SCORED_AT, provenance=provenance)
    report = export_instrument(replace(silver, evidence=evidence)).text
    assert "**Primary drivers:** Unavailable" in report
    for marker in ("C:/", "sentinel", "archive.json", "9178.543", "8917.01", "Private browser history"):
        assert marker not in report


def test_global_export_reuses_the_aligned_shared_model_and_never_substitutes_delivery_text():
    runtime = _runtime()
    snapshot = _snapshot(runtime)
    report = export_global(snapshot, runtime=runtime)
    text = report.text
    assert "**Regime:** Fragmented" in text and "**Cross-asset agreement:** 80%" in text
    assert "**Published priority order:** US10Y → GOLD → XAGUSD" in text
    assert "| XAGUSD | Bullish | +4.0/10 | 72% | 2026-12-11T17:05:04.063000Z | Published model |" in text
    assert "**CIO assessment:** Unavailable" in text
    assert "sentinel legacy CIO" not in text and "Ignored legacy regime" not in text
    fixture = export_global(_snapshot(runtime, mode="fixture"), runtime=runtime).text
    assert "No aligned shared Executive Briefing V2 publication" in fixture
    assert "Synthetic fixture — not production" in fixture
    assert "**Regime:** Fragmented" not in fixture
    assert "Ignored legacy regime" not in fixture


def test_weekly_briefing_preview_and_derived_exports_reuse_one_canonical_silver_projection(monkeypatch):
    from hbe_v6 import wei_publication

    clock = NOW + timedelta(days=1)
    routes = []
    lines = ("High: example primary window", "Low: example primary window", "Next watch: example historical reference")

    def canonical(symbol, *, as_of, catalysts):
        routes.append((symbol, as_of))
        return lines

    monkeypatch.setattr(wei_publication, "briefing_lines", canonical)
    snapshot = _snapshot(now=clock)
    assert weekly_briefing_preview(snapshot["XAGUSD"]) == lines
    reports = (export_instrument(snapshot["XAGUSD"]), export_global(snapshot))
    for report in reports:
        assert report.text.count("Weekly Extreme Intelligence") == 1
        assert all(line in report.text for line in lines)
    assert "Weekly Extreme Intelligence" not in export_instrument(snapshot["GOLD"]).text
    assert "Weekly Extreme Intelligence" not in export_global(_snapshot(now=clock, mode="fixture")).text
    assert routes == [("XAGUSD", clock)] * 3


def test_weekly_briefing_display_omits_empty_and_escapes_its_additive_block(monkeypatch):
    from hbe_v6 import discovery_command

    rendered = []
    monkeypatch.setattr(discovery_command.st, "html", rendered.append)
    _weekly_briefing_section(())
    assert not rendered
    _weekly_briefing_section(("High: <accidental markup>", "Low: example reference"))
    assert len(rendered) == 1
    assert "Weekly Extreme Intelligence" in rendered[0]
    assert "<li>High: &lt;accidental markup&gt;</li>" in rendered[0]
    assert "historical timing reference" in rendered[0]


def test_aligned_cio_section_rejects_secret_links_and_markup_is_non_executable():
    runtime = _runtime()
    runtime["executive_v2_public"] = {
        "schema": "harmonexus.executive-v2.operator.v1", "formatter": "Executive Briefing V2",
        "runtime_id": runtime["runtime_id"], "published_at": PUBLISHED_AT.isoformat(),
        "score_published_at": SCORED_AT.isoformat(),
        "cio_assessment": "USD <context> remains qualified.",
    }
    snapshot = _snapshot(runtime)
    assert r"**CIO assessment:** USD \<context\> remains qualified." in export_global(snapshot, runtime=runtime).text
    for prohibited in ("https://sensitive.example/path", "Analyst at owner@private.example", "C:\\Users\\Owner\\research"):
        runtime["executive_v2_public"]["cio_assessment"] = prohibited
        content = export_global(snapshot, runtime=runtime).text
        assert "**CIO assessment:** Unavailable" in content
        assert prohibited not in content


def test_comparison_remains_model_context_and_withholds_stale_values():
    snapshot = _snapshot()
    report = export_comparison([snapshot["GOLD"], snapshot["XAGUSD"]])
    assert "### GOLD" in report.text and "**Calibrated bias:** +6.0/10" in report.text
    assert "#### GOLD / XAGUSD" in report.text and "Same model direction" in report.text
    assert "**Market-return holdout correlation:** Unavailable" in report.text
    stale = _snapshot(now=NOW + timedelta(days=100))
    report = export_comparison([stale["GOLD"], stale["XAGUSD"]])
    assert "**Calibrated bias:** Unavailable" in report.text
    assert "No simultaneous qualified model directions." in report.text
    assert "+6.0/10" not in report.text


def test_reference_export_has_derived_changes_not_price_history_or_last_level():
    row = load_market_references()["EURGBP"]
    report = export_reference(row).text
    assert "**Publisher:** ECB statistics" in report
    assert "**Latest dated observation period:** " + row.last_on.isoformat() in report
    assert "Published same-series changes" in report and "no calibrated direction or executable quote" in report
    assert str(row.latest) not in report


def test_historical_export_keeps_original_knowledge_and_later_correction_separate():
    score = _score("XAGUSD", 4, **{"Directional Score": -0.5, "Material Change": False, "Open": "raw-feed-sentinel"})
    early = SCORED_AT - timedelta(minutes=3)
    event = ArchiveEvent("Inflation release", NOW + timedelta(days=1), early, "tentative")
    linked = ArchiveAttachments("XAGUSD", SCORED_AT, early, events=(event,))
    original = build_archive([score], as_of=NOW, evidence=(linked,)).records[0]
    corrected = build_archive(
        [{**score, "Strength": 6, "Known At": PUBLISHED_AT.isoformat(), "Supersedes Snapshot": original.snapshot_id}],
        as_of=NOW, kind=ArchiveKind.CORRECTION,
    ).records[0]
    original_report = export_historical(original)
    correction_report = export_historical(corrected)
    assert original_report.filename != correction_report.filename
    assert original.snapshot_id in original_report.text
    assert "**Evidence category:** Original archived observation" in original_report.text
    assert "**Known at (UTC):** 2026-12-11T17:05:04.063000Z" in original_report.text
    assert "Inflation release · tentative" in original_report.text
    assert "**Signed calibrated conviction:** +4.0/10" in original_report.text
    assert "**Stored model directional reading:** -0.5" in original_report.text
    assert "raw-feed-sentinel" not in original_report.text
    assert "**Evidence category:** Later correction" in correction_report.text
    assert "**Original publication (UTC):** 2026-12-11T17:05:04.063000Z" in correction_report.text
    assert "**Known at (UTC):** 2026-12-11T17:07:04.063000Z" in correction_report.text
    assert f"**Supersedes record:** {original.snapshot_id}" in correction_report.text
    assert "**Signed calibrated conviction:** +6.0/10" in correction_report.text
    assert "Inflation release" not in correction_report.text


def test_existing_streamlit_widget_can_download_the_branded_artifact_without_sending():
    app = AppTest.from_string("""
from datetime import datetime
from hbe_v6.intelligence_exports import export_instrument, render_export_button
from hbe_v6.snapshot import build_snapshot

snap = build_snapshot([], now=datetime.fromisoformat('2026-12-11T17:00:00+00:00'), source_mode='fixture')
render_export_button(export_instrument(snap['GOLD']), key='sample-export', label='Download sample Markdown')
""").run()
    assert not app.exception
    assert app.get("download_button")[0].proto.label == "Download sample Markdown"
