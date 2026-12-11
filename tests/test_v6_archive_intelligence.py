from datetime import date, datetime, timedelta, timezone
import json

import pandas as pd
import pytest

from hbe_v6.archive_intelligence import (
    ArchiveAttachments, ArchiveEvent, ArchiveKind, build_archive, export_archive_record, merge_archive,
    restore_archive_record,
)


_DAY = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
_CHECK = datetime(2026, 12, 11, 18, tzinfo=timezone.utc)


def reading(at=_DAY, symbol="XAGUSD", **rest):
    return {
        "As Of": at.isoformat(), "Instrument": symbol, "Direction": "Bullish", "Strength": "7.2",
        "Directional Score": 1.9, "Confidence": 78, "Regime": "Bullish", "Material Change": "true",
        "Strongest Drivers": '[{"factor":"TREND","rawValue":"vendor-secret-marker"}]',
        "Contradictions": "[]", "Prior Direction": "Bullish", "Prior Strength": 7.2, "Score Change": 0.0,
        **rest,
    }


def test_exact_timezone_round_trip_and_conflicting_duplicates_are_quarantined():
    when = _DAY.replace(microsecond=810_000)
    bad_when = when + timedelta(minutes=5)
    other = bad_when + timedelta(minutes=15)
    mayer = when.astimezone(timezone(timedelta(hours=-5)))
    index = build_archive(pd.DataFrame([
        reading(when), reading(mayer), reading(bad_when),
        reading(bad_when, **{"Directional Score": 2.3}), reading(other, "GOLD"),
        {**reading(), "As Of": _DAY.date().isoformat()}, {**reading(), "As Of": pd.NaT},
        reading(_CHECK + timedelta(minutes=1)), reading(symbol="UNKNOWN"),
    ]), as_of=_CHECK)
    assert [row.instrument for row in index.records] == ["GOLD", "XAGUSD"]
    survivor = index.records[1]
    assert survivor.published_at == survivor.known_at == when
    assert survivor.conviction == survivor.signed_conviction == 7.2
    assert survivor.directional_score == 1.9
    assert survivor.snapshot_id == build_archive([reading(mayer)], as_of=_CHECK).records[0].snapshot_id
    assert index.conflicts == 1 and index.rejected == 4
    assert index.conflict_marks[0].published_at == bad_when
    assert index.get(survivor.snapshot_id) == survivor


def test_search_filters_and_event_relevance_are_attached_at_actual_knowledge_time():
    at = _DAY + timedelta(days=1)
    fomc = ArchiveEvent("FOMC decision", at+timedelta(hours=4), at-timedelta(minutes=10))
    later = ArchiveEvent("CPI", at+timedelta(hours=3), at+timedelta(minutes=5))
    offset = at.astimezone(timezone(timedelta(hours=-5)))
    source = build_archive(
        [reading(), reading(at, **{"Regime": "Fragmented"}), reading(at, "DXY"), reading(at, "US2Y", Confidence=31)],
        as_of=_CHECK, evidence=[
            ArchiveAttachments("XAGUSD", offset, at, "Support held", "Close below support", (fomc, later)),
            ArchiveAttachments("DXY", at, later.known_at, "Do not backfill", events=(later,)),
            ArchiveAttachments("US2Y", at, at, events=(ArchiveEvent("Future outcome", later.event_at, at, "recorded"),)),
            ArchiveAttachments("XAGUSD", at+timedelta(milliseconds=1), at, "Different publication"),
        ],
    )
    rows = source.query(asset_class="metal", start=at.date(), end=at.date(), direction="Bullish", regime="Fragmented",
                        minimum_conviction=7, material_change=True, event="fomc")
    assert len(rows) == 1 and rows[0].instrument == "XAGUSD"
    assert rows[0].events == (fomc,) and rows[0].confirmation == "Support held"
    assert rows[0].invalidation == "Close below support"
    assert not source.query(event="CPI") and not source.query(event="Future")
    assert source.query(snapshot_id=rows[0].snapshot_id) == rows
    assert all(not row.events for row in source.query(asset_class="rate"))


def test_later_authorities_have_known_times_and_do_not_replace_original_values():
    original = build_archive([reading()], as_of=_CHECK)
    first, = original.records
    revision_date = _DAY + timedelta(days=1)
    corrected = {**reading(Strength=6.0), "Known At": revision_date.isoformat(), "Supersedes Snapshot": first.snapshot_id}
    corrections = build_archive([corrected], as_of=_CHECK, kind=ArchiveKind.CORRECTION)
    correction, = corrections.records
    assert correction.known_at == revision_date and correction.published_at == first.published_at
    assert correction.supersedes == first.snapshot_id and correction.snapshot_id != first.snapshot_id
    assert not build_archive([corrected], as_of=_DAY, kind=ArchiveKind.CORRECTION).records
    assert not build_archive([{**corrected, "Supersedes Snapshot": "unknown"}],
                             as_of=_CHECK, kind=ArchiveKind.CORRECTION).records
    research = build_archive([corrected], as_of=_CHECK, kind=ArchiveKind.RETROSPECTIVE)
    reconstruction = build_archive([corrected], as_of=_CHECK, kind=ArchiveKind.RECONSTRUCTED)
    union = merge_archive(original, corrections, research, reconstruction)
    assert len(union.records) == 4
    assert union.query(kind=ArchiveKind.ORIGINAL) == (first,)
    assert union.timeline("XAGUSD")[0].record.conviction == 7.2
    assert union.timeline("XAGUSD", kind=ArchiveKind.CORRECTION)[0].previous_id is None
    assert "Separate archive authority" in union.timeline("XAGUSD", kind=ArchiveKind.CORRECTION)[0].coverage_note


def test_thesis_describes_observed_field_changes_but_never_bridges_a_conflict_or_gap():
    next_day = _DAY + timedelta(days=1)
    conflict_at = _DAY + timedelta(days=2)
    later = _DAY + timedelta(days=3)
    far_later = _DAY + timedelta(days=9)
    revised = reading(next_day, Direction="Bearish", Strength=6.5, Confidence=70, Regime="Fragmented",
                      **{"Strongest Drivers": [{"factor": "DXY"}], "Contradictions": [{"factor": "RISK"}]})
    source = build_archive([reading(), revised, reading(conflict_at), reading(conflict_at, Confidence=66),
                            reading(later), reading(far_later)], as_of=far_later, evidence=[
        ArchiveAttachments("XAGUSD", _DAY, _DAY, "Close holds", "Close below prior support"),
        ArchiveAttachments("XAGUSD", next_day, next_day, "Momentum observed", "Close < 29.5"),
    ])
    first, second, after_conflict, after_gap = source.timeline("XAGUSD")
    changes = " ".join(second.changes)
    assert second.previous_id == first.record.snapshot_id
    for label in ("Direction:", "Calibrated strength:", "Confidence:", "Regime:", "Driver list:",
                  "Contradiction list:", "Published confirmation:", "Published invalidation condition:"):
        assert label in changes
    assert after_conflict.previous_id is None and "Archive gap" in after_conflict.coverage_note
    assert after_gap.previous_id is None and "Archive gap" in after_gap.coverage_note
    assert all("Direction:" not in " ".join(step.changes) for step in (after_conflict, after_gap))


def test_workbook_default_neutral_remains_unqualified_and_missing_drivers_are_not_empty():
    oldest = reading(Direction="Neutral", Strength=1.0, Confidence=0, Regime="Neutral",
                     **{"Directional Score": "0.0", "Strongest Drivers": "[]", "Evidence Status": "INSUFFICIENT EVIDENCE"})
    newer = reading(_DAY+timedelta(days=1), **{"Strongest Drivers": {"unexpected": True}})
    rows = build_archive([oldest, newer], as_of=_CHECK).records
    assert rows[1].evidence_status == "INSUFFICIENT EVIDENCE"
    assert rows[1].direction is rows[1].directional_score is rows[1].confidence is None
    assert rows[0].drivers is None and rows[0].contradictions == ()


def test_private_normalization_round_trips_and_will_not_restore_tampered_raw_data():
    event = ArchiveEvent("Policy decision", _DAY+timedelta(hours=1), _DAY)
    index = build_archive(
        [reading(**{"Explanation Trace": "private workbook secret", "recipient": "hidden@local.test"})],
        as_of=_CHECK, evidence=[
            ArchiveAttachments("XAGUSD", _DAY, _DAY, "Breakout test", "C:/Users/owner/private.json", (event,)),
        ],
    )
    record, = index.records
    raw = json.loads(json.dumps(export_archive_record(record)))
    assert "private" not in str(raw) and "vendor-secret-marker" not in str(raw) and "hidden@local.test" not in str(raw)
    assert restore_archive_record(raw, as_of=_CHECK) == record
    assert restore_archive_record({**raw, "material_change": 1}, as_of=_CHECK) is None
    assert restore_archive_record({**raw, "snapshot_id": "manual"}, as_of=_CHECK) is None
    assert restore_archive_record({**raw, "source": "unknown file"}, as_of=_CHECK) is None
    assert restore_archive_record({**raw, "confirmation": "token = leaked"}, as_of=_CHECK) is None
    assert restore_archive_record({**raw, "raw_archive": "data"}, as_of=_CHECK) is None
    assert restore_archive_record(raw, as_of=_DAY-timedelta(milliseconds=1)) is None
    with pytest.raises(ValueError, match="UTC offset"):
        build_archive([], as_of=datetime(2026, 12, 11))


def test_merge_preserves_non_conflicting_supplements_and_persists_conflict_quarantine():
    archive = build_archive([reading()], as_of=_CHECK)
    supplement = build_archive([reading()], as_of=_CHECK, evidence=(
        ArchiveAttachments("XAGUSD", _DAY, _DAY, "Tested", None),
    ))
    combined = merge_archive(archive, supplement)
    assert combined.records == supplement.records and combined.records[0].confirmation == "Tested"
    discrepancy = build_archive([reading(Strength=5)], as_of=_CHECK)
    conflicted = merge_archive(combined, discrepancy)
    assert not conflicted.records and conflicted.conflicts == 1
    assert not merge_archive(conflicted, archive).records


def test_known_stale_or_unavailable_periods_are_not_filled():
    dates = (date(2025, 1, 5), date(2025, 10, 1))
    future = _DAY + timedelta(days=1)
    record = build_archive([reading(), reading(future)], as_of=_DAY)
    assert len(record.records) == 1
    assert not record.query(start=dates[0], end=dates[1])
    assert not record.query(instrument="USDCAD")
