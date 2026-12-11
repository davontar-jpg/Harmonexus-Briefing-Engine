"""Private bounded mirror of qualified original Score_History publications."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3

from .archive_intelligence import (
    ArchiveConflict, ArchiveIndex, ArchiveKind, ArchiveRecord, _record_id,
    export_archive_record, restore_archive_record,
)
from .cio_workspace import OwnerStore
from .registry import load_registry

RETENTION_DAYS = 730
MAX_RECORDS = 25_000
_MAX_PACKET = 16_384
_SCHEMA = 1
_NAME = "intelligence-archive.sqlite3"
_SQL = """
CREATE TABLE IF NOT EXISTS archive_publication (
    snapshot_id TEXT PRIMARY KEY, instrument TEXT NOT NULL, published_at TEXT NOT NULL,
    original_json TEXT CHECK (length(original_json) <= 16384), captured_at TEXT,
    conflict_detected_at TEXT,
    CHECK ((original_json IS NOT NULL AND captured_at IS NOT NULL) OR conflict_detected_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS archive_publication_date ON archive_publication (published_at DESC, snapshot_id);
CREATE TABLE IF NOT EXISTS archive_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class ArchiveCapture:
    captured: int = 0
    unchanged: int = 0
    conflicts: int = 0
    expired: int = 0
    ignored: int = 0
    capped: int = 0


def _utc(as_of):
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("A private archive action requires an explicitly zoned cutoff.")
    return as_of.astimezone(timezone.utc)


def _archive_path(owner_store):
    # Caller supplies the store only after its loopback owner gate has opened.
    # No public/default runtime receives a storage path to probe.
    if not isinstance(owner_store, OwnerStore):
        raise PermissionError("Private archive requires an unlocked owner workspace.")
    owner_store._validate_path()
    path = owner_store._path.with_name(_NAME)
    if (path == owner_store._path or path.is_symlink()
            or path.resolve().parent != owner_store._path.resolve().parent
            or path.exists() and not path.is_file()):
        raise ValueError("Private archive storage is not an approved regular file.")
    return path


@contextmanager
def _write_database(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.execute("PRAGMA secure_delete=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] not in (0, _SCHEMA):
            raise ValueError("Unsupported private archive schema.")
        db.executescript(_SQL)
        db.execute(f"PRAGMA user_version={_SCHEMA}")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def _trim(db, cutoff):
    expired = db.execute("DELETE FROM archive_publication WHERE published_at < ?", (cutoff,)).rowcount
    capped = db.execute("""DELETE FROM archive_publication WHERE snapshot_id IN (
                        SELECT snapshot_id FROM archive_publication ORDER BY published_at DESC,snapshot_id LIMIT -1 OFFSET ?)""",
                        (MAX_RECORDS,)).rowcount
    return expired, capped


def _mark(db, identifier, instrument, published, captured):
    db.execute("""INSERT INTO archive_publication (snapshot_id,instrument,published_at,conflict_detected_at)
                  VALUES (?,?,?,?) ON CONFLICT(snapshot_id) DO UPDATE SET conflict_detected_at =
                  COALESCE(archive_publication.conflict_detected_at, excluded.conflict_detected_at)""",
               (identifier, instrument, published, captured))


def _valid_mark(flag, registry, now):
    if (not isinstance(flag, ArchiveConflict) or flag.kind is not ArchiveKind.ORIGINAL
            or not isinstance(flag.instrument, str) or flag.instrument not in registry):
        return False
    try:
        published = _utc(flag.published_at)
    except (ValueError, OverflowError):
        return False
    return published <= now and flag.snapshot_id == _record_id(flag.instrument, published, published, ArchiveKind.ORIGINAL)


def _canonical(row, now):
    if not isinstance(row, ArchiveRecord) or row.kind is not ArchiveKind.ORIGINAL:
        return None
    try:
        payload = export_archive_record(row)
        serialized = json.dumps(payload, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(serialized) <= _MAX_PACKET and restore_archive_record(payload, as_of=now) == row:
            return serialized
    except (TypeError, ValueError, OverflowError, RecursionError):
        pass
    return None


def capture_local_archive(index, *, owner_store, as_of) -> ArchiveCapture:
    """Mirror canonical originals only; retain but never surface disputed originals."""
    path = _archive_path(owner_store)
    now = _utc(as_of)
    if not isinstance(index, ArchiveIndex):
        raise TypeError("An already qualified archive index is required.")
    if not path.exists() and not index.records and not index.conflict_marks:
        return ArchiveCapture(ignored=index.rejected)
    cutoff = now - timedelta(days=RETENTION_DAYS)
    captured = unchanged = conflicts = expired = capped = 0
    ignored = index.rejected
    registry = load_registry()
    with _write_database(path) as db:
        # Conflicts supplied by the canonical source are tombstones even if
        # neither version was previously captured. Never promote a later lone copy.
        for flag in index.conflict_marks:
            if not _valid_mark(flag, registry, now):
                ignored += 1
                continue
            if flag.published_at < cutoff:
                expired += 1
                continue
            _mark(db, flag.snapshot_id, flag.instrument, _utc(flag.published_at).isoformat(), now.isoformat())
            conflicts += 1
        for row in index.records:
            serialized = _canonical(row, now)
            if serialized is None:
                ignored += 1
                continue
            if row.published_at < cutoff:
                expired += 1
                continue
            prior = db.execute("""SELECT original_json,conflict_detected_at FROM archive_publication
                                  WHERE snapshot_id=?""", (row.snapshot_id,)).fetchone()
            if prior is None:
                db.execute("""INSERT INTO archive_publication
                           (snapshot_id,instrument,published_at,original_json,captured_at) VALUES (?,?,?,?,?)""",
                           (row.snapshot_id, row.instrument, _utc(row.published_at).isoformat(), serialized, now.isoformat()))
                captured += 1
            elif prior[1] is not None or prior[0] != serialized:
                _mark(db, row.snapshot_id, row.instrument, _utc(row.published_at).isoformat(), now.isoformat())
                conflicts += 1
            else:
                unchanged += 1
        aged_out, capped = _trim(db, cutoff.isoformat())
        expired += aged_out
        if capped:
            db.execute("INSERT OR IGNORE INTO archive_metadata VALUES ('cap_detected_at',?)", (now.isoformat(),))
    return ArchiveCapture(captured, unchanged, conflicts, expired, ignored, capped)


def load_local_archive(*, owner_store, as_of) -> ArchiveIndex:
    """Read only; stable original authority and later-discovery conflict boundaries."""
    path = _archive_path(owner_store)
    now = _utc(as_of)
    if not path.exists():
        return ArchiveIndex(())
    records, marks, rejected = [], [], 0
    registry = load_registry()
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA:
            raise ValueError("Unsupported private archive schema.")
        cap = db.execute("SELECT value FROM archive_metadata WHERE key='cap_detected_at'").fetchone()
        truncated = cap is not None and _utc(datetime.fromisoformat(cap[0])) <= now
        for identifier, symbol, dated, payload, captured_at, conflict in db.execute(
            """SELECT snapshot_id,instrument,published_at,original_json,captured_at,conflict_detected_at FROM archive_publication
               WHERE published_at BETWEEN ? AND ? ORDER BY published_at DESC,snapshot_id LIMIT ?""",
            ((now-timedelta(days=RETENTION_DAYS)).isoformat(), now.isoformat(), MAX_RECORDS),
        ):
            mark = None
            try:
                published = _utc(datetime.fromisoformat(dated))
                mark = ArchiveConflict(identifier, symbol, published, ArchiveKind.ORIGINAL)
                if not _valid_mark(mark, registry, now):
                    mark = None
                    raise ValueError
                if conflict is not None and _utc(datetime.fromisoformat(conflict)) <= now:
                    marks.append(mark)
                    continue
                if payload is None:
                    continue  # an original was never verified here
                if _utc(datetime.fromisoformat(captured_at)) > now:
                    continue  # a local capture cannot be known before the capture clock
                if not isinstance(payload, str) or len(payload) > _MAX_PACKET:
                    raise ValueError
                row = restore_archive_record(json.loads(payload), as_of=now)
                if (row is None or row.kind is not ArchiveKind.ORIGINAL or row.snapshot_id != identifier
                        or row.published_at != published or row.instrument != symbol):
                    raise ValueError
            except (TypeError, ValueError, OverflowError, RecursionError):
                rejected += 1
                if mark is not None:
                    marks.append(mark)  # don't compare a thesis across an unreadable stored observation
                continue
            records.append(row)
    return ArchiveIndex(tuple(records), tuple(marks), rejected, truncated)
