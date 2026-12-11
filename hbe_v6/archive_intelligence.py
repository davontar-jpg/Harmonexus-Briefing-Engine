"""Point-in-time projections of retained score publications, never a score backfill."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from hashlib import sha256
from itertools import islice
import json
from math import isfinite
from numbers import Real
import re

from directional_display import signed_bias
from security_redaction import redact_text

from .registry import load_registry


_FIELDS = (
    "As Of", "Instrument", "Direction", "Regime", "Strength", "Directional Score", "Confidence",
    "Evidence Status", "Material Change", "Prior Direction", "Prior Strength", "Score Change",
    "Strongest Drivers", "Contradictions", "Primary Drivers", "Known At", "Supersedes Snapshot",
)
_DIRECTIONS = frozenset({"Bullish", "Bearish", "Neutral"})
_REGIMES = _DIRECTIONS | {"Fragmented"}
_QUALITY = frozenset({"STRONG", "WEAK", "PROVISIONAL", "INSUFFICIENT EVIDENCE"})
_FACTORS = frozenset("DXY REAL10Y US2Y US5Y US10Y US30Y POSITIONING COMMERCIAL OI RISK TREND FED INFLATION".split())
_MAX_ROWS = 10_000
_CONTINUITY = timedelta(days=4)


class ArchiveKind(str, Enum):
    ORIGINAL = "original"
    CORRECTION = "correction"
    RETROSPECTIVE = "retrospective"
    RECONSTRUCTED = "reconstructed"
    FIXTURE = "fixture"


_SOURCES = {
    ArchiveKind.ORIGINAL: "Workbook Score_History",
    ArchiveKind.CORRECTION: "Explicit archive correction",
    ArchiveKind.RETROSPECTIVE: "Retrospective research record",
    ArchiveKind.RECONSTRUCTED: "Reconstructed historical analysis",
    ArchiveKind.FIXTURE: "Synthetic fixture",
}


@dataclass(frozen=True, slots=True)
class ArchiveEvent:
    label: str
    event_at: datetime
    known_at: datetime
    status: str = "scheduled"


@dataclass(frozen=True, slots=True)
class ArchiveAttachments:
    """Trusted supplement explicitly tied to an instrument's score publication."""
    instrument: str
    published_at: datetime
    known_at: datetime
    confirmation: str | None = None
    invalidation: str | None = None
    events: tuple[ArchiveEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class ArchiveRecord:
    snapshot_id: str
    instrument: str
    asset_class: str
    published_at: datetime
    known_at: datetime
    kind: ArchiveKind
    source: str
    supersedes: str | None
    direction: str | None
    regime: str | None
    conviction: float | None
    directional_score: float | None
    signed_conviction: float | None
    confidence: float | None
    material_change: bool | None
    drivers: tuple[str, ...] | None
    contradictions: tuple[str, ...] | None
    confirmation: str | None = None
    invalidation: str | None = None
    events: tuple[ArchiveEvent, ...] = ()
    evidence_status: str | None = None
    prior_direction: str | None = None
    prior_conviction: float | None = None
    published_conviction_change: float | None = None
    published_driver_changes: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ArchiveConflict:
    snapshot_id: str
    instrument: str
    published_at: datetime
    kind: ArchiveKind


@dataclass(frozen=True, slots=True)
class ThesisStep:
    record: ArchiveRecord
    previous_id: str | None
    changes: tuple[str, ...]
    coverage_note: str


@dataclass(frozen=True, slots=True)
class ArchiveIndex:
    records: tuple[ArchiveRecord, ...]
    conflict_marks: tuple[ArchiveConflict, ...] = ()
    rejected: int = 0
    truncated: bool = False

    @property
    def conflicts(self) -> int:
        return len(self.conflict_marks)

    def get(self, snapshot_id: str) -> ArchiveRecord | None:
        return next((row for row in self.records if row.snapshot_id == snapshot_id), None)

    def query(
        self, *, instrument=None, asset_class=None, start=None, end=None, direction=None, regime=None,
        minimum_conviction=None, material_change=None, event=None, snapshot_id=None, kind=None,
    ) -> tuple[ArchiveRecord, ...]:
        """Inclusive UTC publication dates. Knowledge cut-off applies at construction."""
        event = event.strip().casefold() if isinstance(event, str) else None
        snapshot_id = snapshot_id.strip().casefold() if isinstance(snapshot_id, str) else None
        return tuple(row for row in self.records if
                     (not instrument or row.instrument == instrument)
                     and (not asset_class or row.asset_class == asset_class)
                     and (start is None or row.published_at.date() >= start)
                     and (end is None or row.published_at.date() <= end)
                     and (not direction or row.direction == direction)
                     and (not regime or row.regime == regime)
                     and (minimum_conviction is None or row.conviction is not None
                          and row.conviction >= minimum_conviction)
                     and (material_change is None or row.material_change is material_change)
                     and (not event or any(event in item.label.casefold() for item in row.events))
                     and (not snapshot_id or row.snapshot_id.casefold().startswith(snapshot_id))
                     and (not kind or row.kind == kind))

    def timeline(self, instrument: str, *, kind=ArchiveKind.ORIGINAL) -> tuple[ThesisStep, ...]:
        """Compare only successive same-kind records; never rewrite the original stream."""
        flags = {mark.published_at for mark in self.conflict_marks if mark.instrument == instrument
                 and mark.kind == kind}
        result = []
        prior = None
        for row in reversed(self.query(instrument=instrument, kind=kind)):
            broken = prior is not None and (
                row.published_at - prior.published_at > _CONTINUITY
                or any(prior.published_at <= stamp <= row.published_at for stamp in flags)
                or row.prior_direction is not None and prior.direction is not None
                and row.prior_direction != prior.direction
                or row.prior_conviction is not None and prior.conviction is not None
                and row.prior_conviction != prior.conviction
                or not prior.published_at < row.published_at
            )
            if kind not in (ArchiveKind.ORIGINAL, ArchiveKind.FIXTURE):
                note = "Separate archive authority; not part of the original thesis sequence."
                matched = None
            elif prior is None:
                note = "First retained publication; earlier thesis evidence is unavailable here."
                matched = None
            elif broken:
                note = "Archive gap, conflicting publication, or mismatched prior; continuity is not established."
                matched = None
            else:
                note = "Compared with the previous retained publication, not an explanation of market causation."
                matched = prior
            result.append(ThesisStep(row, matched.snapshot_id if matched else None, _changes(matched, row), note))
            prior = row
        return tuple(result)


def _utc(value) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if isinstance(stamp, datetime) and stamp.utcoffset() is not None:
            return stamp.astimezone(timezone.utc)
    except (TypeError, OverflowError, ValueError):
        pass
    return None


def _number(value, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, (Real, str)):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) and minimum <= result <= maximum else None


def _choice(value, choices):
    return value if isinstance(value, str) and value in choices else None


def _factors(value, *, plain=False):
    if isinstance(value, str):
        if len(value) > 16_384:
            return None
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, (list, tuple)) or len(value) > 3:
        return None
    labels = []
    for item in value:
        factor = item if plain else item.get("factor") if isinstance(item, Mapping) else None
        if not isinstance(factor, str) or factor not in _FACTORS or factor in labels:
            return None
        labels.append(factor)
    return tuple(labels)


def _boolean(value):
    if isinstance(value, str):
        return {"true": True, "false": False}.get(value.strip().casefold())
    return value if type(value) is bool else None


def _statement(value, limit=240):
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        return None
    unsafe = r"[/\\]{2}|[A-Za-z]:[\\/]|(?:^|\s)/(?:[\w.-]+/)+|<\s*/?\s*[a-z]|\b[A-Za-z0-9_-]+\.(xlsx|json|csv|sqlite)\b"
    if not value.isprintable() or redact_text(value) != value or re.search(unsafe, value, re.I):
        return None
    return value.strip()


def _event(event, cut_off: datetime):
    if not isinstance(event, ArchiveEvent):
        return None
    label = _statement(event.label, 100)
    event_at, known_at = _utc(event.event_at), _utc(event.known_at)
    status = _choice(event.status, frozenset({"scheduled", "recorded", "tentative", "cancelled", "early close", "closure"}))
    if not label or event_at is None or known_at is None or known_at > cut_off or status is None:
        return None
    if status == "recorded" and event_at > known_at:
        return None
    return ArchiveEvent(label, event_at, known_at, status)


def _record_id(instrument, published, known, kind):
    payload = "|".join(("hx-archive-v1", instrument, published.isoformat(), known.isoformat(), kind.value))
    return f"hx-{published:%Y%m%dT%H%M%S}-{sha256(payload.encode()).hexdigest()[:16]}"


def _rows(history):
    if hasattr(history, "to_dict") and hasattr(history, "columns"):
        history = history.iloc[-_MAX_ROWS-1 :].loc[:, [key for key in _FIELDS if key in history.columns]].to_dict(orient="records")
    if isinstance(history, Iterable) and not isinstance(history, (str, bytes, Mapping)):
        return tuple(islice(history, _MAX_ROWS+1))
    return ()


def _record(row, *, cutoff, kind, registry) -> ArchiveRecord | None:
    if not isinstance(row, Mapping):
        return None
    symbol, published = row.get("Instrument"), _utc(row.get("As Of"))
    if not isinstance(symbol, str) or symbol not in registry or published is None or published > cutoff:
        return None
    archival = kind in (ArchiveKind.ORIGINAL, ArchiveKind.FIXTURE)
    known = published if archival else _utc(row.get("Known At"))
    if known is None or known > cutoff or (not archival and known <= published):
        return None
    supersedes = None
    if kind is ArchiveKind.CORRECTION:
        supersedes = _record_id(symbol, published, published, ArchiveKind.ORIGINAL)
        if row.get("Supersedes Snapshot") != supersedes:
            return None
    direction, regime = _choice(row.get("Direction"), _DIRECTIONS), _choice(row.get("Regime"), _REGIMES)
    conviction = _number(row.get("Strength"), 1, 10)
    score = _number(row.get("Directional Score"), -10, 10)
    confidence = _number(row.get("Confidence"), 0, 100)
    material = _boolean(row.get("Material Change"))
    drivers, contradictions = _factors(row.get("Strongest Drivers")), _factors(row.get("Contradictions"))
    quality = _choice(row.get("Evidence Status"), _QUALITY)
    prior = _choice(row.get("Prior Direction"), _DIRECTIONS)
    prior_strength = _number(row.get("Prior Strength"), 1, 10)
    conv_delta = _number(row.get("Score Change"), -9, 9)
    changed_drivers = _factors(row.get("Primary Drivers"))
    # The stream can contain the scorer's placeholder for no observations. Do
    # not reinterpret its neutral/0 defaults as historically established evidence.
    if quality == "INSUFFICIENT EVIDENCE" and confidence == 0 and not drivers:
        direction = regime = conviction = score = confidence = material = contradictions = None
        conv_delta = changed_drivers = None
    if all(value is None for value in (direction, conviction, score, confidence, material, regime,
                                        quality, drivers, contradictions, conv_delta, changed_drivers)):
        return None
    return ArchiveRecord(
        _record_id(symbol, published, known, kind), symbol, registry[symbol].asset_class, published, known, kind,
        _SOURCES[kind], supersedes, direction, regime, conviction, score, signed_bias(direction, conviction),
        confidence, material, drivers, contradictions, evidence_status=quality, prior_direction=prior,
        prior_conviction=prior_strength, published_conviction_change=conv_delta,
        published_driver_changes=changed_drivers,
    )


def _attach(record, attachments):
    confirmations, invalidations, events = set(), set(), set()
    for attachment in attachments:
        known = _utc(attachment.known_at)
        if known is None or known > record.known_at:
            continue
        if (label := _statement(attachment.confirmation)) is not None:
            confirmations.add(label)
        if (label := _statement(attachment.invalidation)) is not None:
            invalidations.add(label)
        if isinstance(attachment.events, (tuple, list)) and len(attachment.events) <= 12:
            events.update(clean for raw in attachment.events if (clean := _event(raw, known)) is not None)
    # Conflicting statements are withheld, rather than chosen by arrival order.
    event_versions = {}
    for event in events:
        key = (event.label, event.event_at)
        version, current = event_versions.get(key, (event.known_at, []))
        if event.known_at >= version:
            event_versions[key] = (event.known_at, ([*current, event] if event.known_at == version else [event]))
    latest = [version[0] for _, version in event_versions.values() if len(version) == 1]
    return replace(record,
                   confirmation=next(iter(confirmations)) if len(confirmations) == 1 else None,
                   invalidation=next(iter(invalidations)) if len(invalidations) == 1 else None,
                   events=tuple(sorted(latest, key=lambda item: (item.event_at, item.label))[:12]))


def _marks(row):
    return ArchiveConflict(row.snapshot_id, row.instrument, row.published_at, row.kind)


def _index(records, conflicts, rejected, truncated):
    return ArchiveIndex(
        tuple(sorted(records, key=lambda r: (r.known_at, r.published_at, r.snapshot_id), reverse=True)),
        tuple(sorted(conflicts, key=lambda mark: mark.snapshot_id)), rejected, truncated,
    )


def build_archive(history, *, as_of, kind=ArchiveKind.ORIGINAL, evidence=()) -> ArchiveIndex:
    """Bounded projection. Source kind is asserted by the caller, never a row claim."""
    cutoff = _utc(as_of)
    if cutoff is None:
        raise ValueError("Archive reads require an explicit UTC offset.")
    kind = ArchiveKind(kind)
    registry = load_registry()
    records, conflicts, rejected = {}, {}, 0
    attachments = {}
    for item in islice(evidence, _MAX_ROWS):
        if isinstance(item, ArchiveAttachments) and isinstance(item.instrument, str):
            key = (item.instrument, _utc(item.published_at))
            attachments.setdefault(key, []).append(item)
    rows = _rows(history)
    for raw in rows[-_MAX_ROWS:]:
        datum = _record(raw, cutoff=cutoff, kind=kind, registry=registry)
        if datum is None:
            rejected += 1
            continue
        key = datum.snapshot_id
        if key not in conflicts:
            if key in records and records[key] != datum:
                conflicts[key] = _marks(datum)
                records.pop(key)
            else:
                records[key] = datum
    return _index((_attach(row, attachments[(row.instrument, row.published_at)])
                   if (row.instrument, row.published_at) in attachments else row for row in records.values()),
                  conflicts.values(), rejected, len(rows) > _MAX_ROWS)


def merge_archive(*indexes: ArchiveIndex) -> ArchiveIndex:
    """Merge retained read views; any conflicting original is quarantined."""
    conflicts = {flag.snapshot_id: flag for index in indexes for flag in index.conflict_marks}
    records = {}
    for index in indexes:
        for row in index.records:
            key = row.snapshot_id
            if key in conflicts:
                continue
            old = records.get(key)
            if old is not None:
                fields = ("confirmation", "invalidation", "events")
                if (replace(old, confirmation=None, invalidation=None, events=()) !=
                        replace(row, confirmation=None, invalidation=None, events=())
                        or any(getattr(old, name) and getattr(row, name) and getattr(old, name) != getattr(row, name)
                               for name in fields)):
                    conflicts[key] = _marks(row)
                    records.pop(key)
                    continue
                row = replace(row, **{name: getattr(row, name) or getattr(old, name) for name in fields})
            records[key] = row
    return _index(records.values(), conflicts.values(), sum(index.rejected for index in indexes),
                  any(index.truncated for index in indexes))


def export_archive_record(record: ArchiveRecord) -> dict:
    """Return a JSON-safe, versioned archive record, never an underlying source row."""
    if not isinstance(record, ArchiveRecord):
        raise TypeError("Only a qualified archive record can be serialized.")

    def factors(labels):
        return None if labels is None else list(labels)

    return {
        "version": 1,
        "snapshot_id": record.snapshot_id,
        "instrument": record.instrument,
        "asset_class": record.asset_class,
        "published_at": record.published_at.isoformat(),
        "known_at": record.known_at.isoformat(),
        "kind": record.kind.value,
        "source": record.source,
        "supersedes": record.supersedes,
        "direction": record.direction,
        "regime": record.regime,
        "conviction": record.conviction,
        "directional_score": record.directional_score,
        "signed_conviction": record.signed_conviction,
        "confidence": record.confidence,
        "material_change": record.material_change,
        "drivers": factors(record.drivers),
        "contradictions": factors(record.contradictions),
        "confirmation": record.confirmation,
        "invalidation": record.invalidation,
        "events": [
            {"label": event.label, "event_at": event.event_at.isoformat(),
             "known_at": event.known_at.isoformat(), "status": event.status}
            for event in record.events
        ],
        "evidence_status": record.evidence_status,
        "prior_direction": record.prior_direction,
        "prior_conviction": record.prior_conviction,
        "published_conviction_change": record.published_conviction_change,
        "published_driver_changes": factors(record.published_driver_changes),
    }


def restore_archive_record(payload, *, as_of) -> ArchiveRecord | None:
    """Revalidate a saved normalized record, including ID, absence, and knowledge cutoff."""
    if not isinstance(payload, Mapping) or type(payload.get("version")) is not int or payload.get("version") != 1:
        return None
    cutoff = _utc(as_of)
    if cutoff is None:
        raise ValueError("Archive restores require an explicit UTC offset.")
    try:
        kind = ArchiveKind(payload.get("kind"))
    except (TypeError, ValueError):
        return None

    def factors(key):
        raw = payload.get(key)
        labels = _factors(raw, plain=True) if isinstance(raw, list) else None
        return None if labels is None else [{"factor": label} for label in labels]

    record = _record({
        "Instrument": payload.get("instrument"), "As Of": payload.get("published_at"), "Known At": payload.get("known_at"),
        "Supersedes Snapshot": payload.get("supersedes"),
        "Direction": payload.get("direction"), "Regime": payload.get("regime"), "Strength": payload.get("conviction"),
        "Directional Score": payload.get("directional_score"), "Confidence": payload.get("confidence"),
        "Material Change": payload.get("material_change"), "Strongest Drivers": factors("drivers"),
        "Contradictions": factors("contradictions"), "Evidence Status": payload.get("evidence_status"),
        "Prior Direction": payload.get("prior_direction"), "Prior Strength": payload.get("prior_conviction"),
        "Score Change": payload.get("published_conviction_change"), "Primary Drivers": factors("published_driver_changes"),
    }, cutoff=cutoff, kind=kind, registry=load_registry())
    raw_events = payload.get("events")
    if record is None or not isinstance(raw_events, list) or len(raw_events) > 12:
        return None
    events = []
    for raw in raw_events:
        if not isinstance(raw, dict) or set(raw) != {"label", "event_at", "known_at", "status"}:
            return None
        entry = _event(ArchiveEvent(**raw), record.known_at)
        if entry is None:
            return None
        events.append(entry)
    record = _attach(record, (ArchiveAttachments(
        record.instrument, record.published_at, record.known_at,
        payload.get("confirmation"), payload.get("invalidation"), tuple(events),
    ),))
    try:
        clean = json.dumps(export_archive_record(record), allow_nan=False, sort_keys=True, separators=(",", ":"))
        supplied = json.dumps(dict(payload), allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    return record if clean == supplied else None


def _changes(prior, row):
    changes = []
    if row.material_change is True:
        changes.append("Material change flagged in the published reading.")
    if prior is None:
        return tuple(changes)
    for label, old, new in (
        ("Direction", prior.direction, row.direction), ("Regime", prior.regime, row.regime),
        ("Published confirmation", prior.confirmation, row.confirmation),
        ("Published invalidation condition", prior.invalidation, row.invalidation),
    ):
        if old is not None and new is not None and old != new:
            changes.append(f"{label}: {old} → {new}.")
        elif new is not None and old is None and label in ("Published confirmation", "Published invalidation condition"):
            changes.append(f"{label} first recorded in the retained comparison: {new}.")
    for label, old, new, unit in (
        ("Calibrated strength", prior.conviction, row.conviction, "/10"),
        ("Confidence", prior.confidence, row.confidence, "%"),
    ):
        if old is not None and new is not None and old != new:
            changes.append(f"{label}: {old:g}{unit} → {new:g}{unit}.")
    for label, old, new in (("Driver list", prior.drivers, row.drivers),
                            ("Contradiction list", prior.contradictions, row.contradictions)):
        if old is not None and new is not None and old != new:
            changes.append(f"{label}: {', '.join(old) if old else 'none recorded'} → "
                           f"{', '.join(new) if new else 'none recorded'}.")
    for event in row.events:
        if not any(old.label == event.label and old.event_at == event.event_at and old.status == event.status
                   for old in prior.events):
            changes.append(f"Archived catalyst context: {event.label} ({event.status}).")
    return tuple(changes)
