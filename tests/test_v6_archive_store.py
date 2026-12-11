"""Private mirror authorization, immutable originals and bounded retention."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from hbe_v6 import archive_store as mirror
from hbe_v6.archive_intelligence import ArchiveKind, build_archive, export_archive_record
from hbe_v6.cio_workspace import OwnerStore

NOW = datetime(2026, 12, 11, 19, tzinfo=timezone.utc)


def _score(stamp, **extras):
    return {"As Of": stamp.isoformat(), "Instrument": "XAGUSD", "Direction": "Bullish",
            "Regime": "Bullish", "Strength": 6.4, "Confidence": 76,
            "Strongest Drivers": '[{"factor": "DXY", "privateData": "IGNORE-ME"}]',
            "Contradictions": '[{"factor": "REAL10Y"}]',
            "raw_private_secret": "NOT-A-PUBLISHABLE-FIELD", **extras}


def _archive_path(owner_store):
    return owner_store._path.with_name("intelligence-archive.sqlite3")


def test_public_and_unopened_owner_do_not_create_a_private_store(tmp_path):
    empty = build_archive([], as_of=NOW)
    with pytest.raises(PermissionError, match="unlocked"):
        mirror.capture_local_archive(empty, owner_store=None, as_of=NOW)
    with pytest.raises(PermissionError, match="unlocked"):
        mirror.load_local_archive(owner_store=None, as_of=NOW)
    owner = OwnerStore(tmp_path/"retained"/"workspace.sqlite3")
    assert mirror.load_local_archive(owner_store=owner, as_of=NOW).records == ()
    assert mirror.capture_local_archive(empty, owner_store=owner, as_of=NOW).captured == 0
    assert not owner._path.parent.exists()
    with pytest.raises(ValueError, match="zoned"):
        mirror.load_local_archive(owner_store=owner, as_of=NOW.replace(tzinfo=None))


def test_qualified_records_survive_across_store_instances_without_raw_or_duplicate_data(tmp_path):
    owner = OwnerStore(tmp_path/"private"/"workspace.sqlite3")
    index = build_archive([_score(NOW-timedelta(minutes=70))], as_of=NOW)
    original = index.records[0]
    assert mirror.capture_local_archive(index, owner_store=owner, as_of=NOW).captured == 1
    assert mirror.load_local_archive(owner_store=owner, as_of=NOW-timedelta(minutes=1)).records == ()
    second_owner = OwnerStore(owner._path)
    assert mirror.capture_local_archive(index, owner_store=second_owner,
                                        as_of=NOW+timedelta(hours=1)).unchanged == 1
    assert mirror.load_local_archive(owner_store=second_owner, as_of=NOW).records == (original,)
    assert not owner._path.exists(), "The record archive does not touch notes/preferences storage"
    path = _archive_path(owner)
    assert b"IGNORE-ME" not in path.read_bytes() and b"NOT-A-PUBLISHABLE-FIELD" not in path.read_bytes()
    with closing(sqlite3.connect(path)) as db:
        value, = db.execute("SELECT original_json FROM archive_publication").fetchone()
        assert json.loads(value) == export_archive_record(original)


def test_changed_duplicate_quarantines_identity_and_keeps_original_unchanged(tmp_path):
    owner = OwnerStore(tmp_path/"workspace.sqlite3")
    stamp = NOW-timedelta(days=3)
    initial = build_archive([_score(stamp)], as_of=NOW)
    overwrite = build_archive([_score(stamp, Strength=8.2)], as_of=NOW)
    assert initial.records[0].snapshot_id == overwrite.records[0].snapshot_id
    mirror.capture_local_archive(initial, owner_store=owner, as_of=NOW)
    later = NOW+timedelta(days=1)
    assert mirror.capture_local_archive(overwrite, owner_store=owner, as_of=later).conflicts == 1
    assert mirror.load_local_archive(owner_store=owner, as_of=NOW).records == initial.records
    index = mirror.load_local_archive(owner_store=owner, as_of=later)
    assert not index.records
    assert index.conflict_marks[0].snapshot_id == initial.records[0].snapshot_id
    assert mirror.capture_local_archive(initial, owner_store=owner, as_of=later).conflicts == 1
    with closing(sqlite3.connect(_archive_path(owner))) as db:
        value, = db.execute("SELECT original_json FROM archive_publication").fetchone()
        assert json.loads(value)["conviction"] == 6.4


def test_preexisting_workbook_conflict_remains_quarantined_and_fixtures_are_ignored(tmp_path):
    owner = OwnerStore(tmp_path/"workspace.sqlite3")
    stamp = NOW-timedelta(days=3)
    first = build_archive([_score(stamp), _score(stamp, Confidence=12)], as_of=NOW)
    assert mirror.capture_local_archive(first, owner_store=owner, as_of=NOW).conflicts == 1
    isolated_row = build_archive([_score(stamp)], as_of=NOW)
    assert mirror.capture_local_archive(isolated_row, owner_store=owner, as_of=NOW).conflicts == 1
    fixture = build_archive([_score(stamp+timedelta(days=1))], as_of=NOW, kind=ArchiveKind.FIXTURE)
    assert mirror.capture_local_archive(fixture, owner_store=owner, as_of=NOW).ignored == 1
    index = mirror.load_local_archive(owner_store=owner, as_of=NOW)
    assert not index.records and index.conflicts == 1


def test_cap_and_retention_bound_persisted_rows_and_the_read_view(tmp_path, monkeypatch):
    monkeypatch.setattr(mirror, "MAX_RECORDS", 2)
    owner = OwnerStore(tmp_path/"workspace.sqlite3")
    stamps = [NOW-timedelta(days=days) for days in (800, 729, 300, 3)]
    index = build_archive([_score(stamp) for stamp in stamps], as_of=NOW)
    result = mirror.capture_local_archive(index, owner_store=owner, as_of=NOW)
    assert (result.captured, result.expired, result.capped) == (3, 1, 1)
    retained = mirror.load_local_archive(owner_store=owner, as_of=NOW)
    assert [row.published_at for row in retained.records] == [stamps[-1], stamps[-2]]
    assert retained.truncated
    future = NOW+timedelta(days=500)
    assert len(mirror.load_local_archive(owner_store=owner, as_of=future).records) == 1
    result = mirror.capture_local_archive(build_archive([], as_of=future), owner_store=owner, as_of=future)
    assert result.expired == 1
    with closing(sqlite3.connect(_archive_path(owner))) as db:
        assert db.execute("SELECT count(*) FROM archive_publication").fetchone() == (1,)


def test_malformed_private_record_is_rejected_and_breaks_thesis_continuity(tmp_path):
    owner = OwnerStore(tmp_path/"workspace.sqlite3")
    points = [NOW-timedelta(days=n) for n in (3, 2, 1)]
    index = build_archive([_score(points[0]), _score(points[1]), _score(points[2], Strength=7.2)], as_of=NOW)
    mirror.capture_local_archive(index, owner_store=owner, as_of=NOW)
    broken = index.records[1]
    with closing(sqlite3.connect(_archive_path(owner))) as db, db:
        db.execute("UPDATE archive_publication SET original_json='{}' WHERE snapshot_id=?", (broken.snapshot_id,))
    loaded = mirror.load_local_archive(owner_store=owner, as_of=NOW)
    assert loaded.rejected == 1 and loaded.conflict_marks[0].snapshot_id == broken.snapshot_id
    assert loaded.timeline("XAGUSD")[-1].previous_id is None
