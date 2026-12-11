"""Replay the validated private Silver archive; no network or database writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import zlib
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_calendar import dukascopy_silver_holiday_risks, dukascopy_silver_weeks
from hbe_v6.weekly_extremes import Bar, Series, build_study
from silver_candle_store import EV, MAX_BYTES, parse

UTC = timezone.utc
NY = ZoneInfo("America/New_York")
MINUTES = 5
SECONDS = MINUTES * 60
PRIVATE_DIR = Path(".secrets/wei-001")
RESULT_FILE = "weekly-extremes.json"
SOURCE_URL = "https://evtradelabs.com/data"
IMPORT_URL = re.compile(r"https://evtradelabs\.com/api/simulator/data/XAGUSD/M5/(20\d{2})\.json\.gz")
SHA256 = re.compile(r"[0-9a-f]{64}")


class ArchiveError(ValueError):
    """Safe, deliberately path-free error shown to the operator."""


def parse_as_of(value: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() == timedelta(0):
            return stamp.astimezone(UTC)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("--as-of requires an ISO-8601 UTC timestamp with Z or +00:00")


def _private_output(path: Path) -> Path:
    if str(path).startswith("\\\\"):
        raise ArchiveError("The output must be local")
    anchor = ROOT / PRIVATE_DIR
    dest = ((ROOT / path) if not path.is_absolute() else path).resolve()
    if anchor.resolve() != anchor or not dest.is_relative_to(anchor):
        raise ArchiveError("Output must remain inside the repository's ignored .secrets/wei-001 directory")
    if (dest / RESULT_FILE).exists() or (dest / RESULT_FILE).is_symlink():
        raise ArchiveError("Evidence already exists there; choose a new run directory")
    return dest


def _stable_signature(path: Path) -> tuple[int, int, int, int]:
    if any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        raise ArchiveError("Archive is not a closed SQLite snapshot; do not analyze a live or journaled database")
    if not path.is_file():
        raise ArchiveError("The specified SQLite snapshot is not a local file")
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _utc(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


def _calendar_through(as_of: datetime):
    local = as_of.astimezone(NY)
    day = local.weekday()
    shift = 5 if day == 6 and local.hour >= 18 else 4 - day
    return local.date() + timedelta(days=shift)


def _validated_imports(db: sqlite3.Connection) -> tuple[dict, list[dict]]:
    n, distinct, first, last, invalid = db.execute(
        """SELECT count(*), count(DISTINCT epoch), min(epoch), max(epoch),
           sum(CASE WHEN typeof(epoch) != 'integer' OR epoch <= 0 OR epoch % ? != 0
           OR o IS NULL OR h IS NULL OR l IS NULL OR c IS NULL OR h >= 1.0e18 OR l <= 0
           OR h < max(o,l,c) OR l > min(o,h,c) OR typeof(h) NOT IN ('real','integer')
           OR typeof(l) NOT IN ('real','integer') OR typeof(o) NOT IN ('real','integer')
           OR typeof(c) NOT IN ('real','integer') THEN 1 ELSE 0 END)
           FROM candles WHERE provider=? AND minutes=?""",
        (SECONDS, EV, MINUTES),
    ).fetchone()
    if not n or n != distinct or invalid:
        raise ArchiveError("The exact EV/Dukascopy M5 bid cohort is absent or contains duplicate, unaligned or invalid candles")

    records = []
    prior_end = 0
    for digest, url, count, start, end, acquired_at in db.execute(
        """SELECT digest,url,n,first_epoch,last_epoch,acquired_utc FROM imports
           WHERE provider=? ORDER BY first_epoch""",
        (EV,),
    ):
        match = IMPORT_URL.fullmatch(url)
        if (not match or not SHA256.fullmatch(digest) or count <= 0 or
                not (prior_end < start <= end) or
                _utc(start).year != int(match[1]) or _utc(end).year != int(match[1])):
            raise ArchiveError("EV/Dukascopy import identity or year boundary could not be validated")
        acquired_at = datetime.fromisoformat(acquired_at)
        if acquired_at.utcoffset() is None or acquired_at.timestamp() < end + SECONDS:
            raise ArchiveError("Archive acquisition has an unresolved timezone or precedes the recorded closed candles")
        actual = db.execute(
            """SELECT count(*),min(epoch),max(epoch) FROM candles
               WHERE provider=? AND minutes=? AND epoch BETWEEN ? AND ?""",
            (EV, MINUTES, start, end),
        ).fetchone()
        if actual != (count, start, end):
            raise ArchiveError("Archive import ledger disagrees with the normalized cohort")
        records.append({"year": int(match[1]), "sha256": digest, "bars": count,
                        "firstBarStartUtc": _utc(start).isoformat(), "lastBarStartUtc": _utc(end).isoformat(),
                        "recordedAcquisitionUtc": acquired_at.astimezone(UTC).isoformat()})
        prior_end = end
    if not records or sum(row["bars"] for row in records) != n:
        raise ArchiveError("Normalized candles cannot all be traced to the provider import ledger")
    source = {"provider": EV, "home": SOURCE_URL, "priceSide": "bid", "minutes": MINUTES, "bars": n,
              "firstBarStartUtc": _utc(first).isoformat(), "lastBarStartUtc": _utc(last).isoformat(),
              "lastBarCloseUtc": _utc(last + SECONDS).isoformat()}
    return source, records


def _sample_weeks(study, sample_size: int = 6) -> list:
    complete = [week for week in study.weeks if week.status == "complete"]
    size = min(sample_size, len(complete))
    if size < 2:
        return complete
    # Include the archive ends and both nominal US clock regimes, when the
    # qualifying dates near the 2024 switch are present. Spread other checks.
    anchors = (date(2024, 3, 8), date(2024, 11, 8))
    selected = {0, len(complete) - 1}
    selected.update(i for i, week in enumerate(complete) if size >= 6 and week.week_end in anchors)
    for i in range(size):
        if len(selected) >= size:
            break
        selected.add(round(i * (len(complete) - 1) / (size - 1)))
    return [complete[i] for i in sorted(selected)]


def _expected_comparison(week) -> tuple:
    return (week.high.price, week.low.price, week.weekly_open, week.weekly_close,
            int(week.high.first.start_utc.timestamp()), int(week.high.last.start_utc.timestamp()),
            week.high.occurrence_count, int(week.low.first.start_utc.timestamp()),
            int(week.low.last.start_utc.timestamp()), week.low.occurrence_count, week.expected_bars)


def _verify_sample_sql(db: sqlite3.Connection, sample: list) -> int:
    for week in sample:
        start, end = int(week.open_at.timestamp()), int(week.close_at.timestamp())
        h, l, min_ts, max_ts, count = db.execute(
            """SELECT max(h),min(l),min(epoch),max(epoch),count(*) FROM candles
               WHERE provider=? AND minutes=? AND epoch>=? AND epoch<?""",
            (EV, MINUTES, start, end),
        ).fetchone()
        opened, closed = [db.execute(f"SELECT {column} FROM candles WHERE provider=? AND minutes=? AND epoch=?",
                                    (EV, MINUTES, stamp)).fetchone()[0]
                          for column, stamp in (("o", min_ts), ("c", max_ts))]
        extrema = []
        for column, price in (("h", h), ("l", l)):
            extrema.extend(db.execute(
                f"""SELECT min(epoch),max(epoch),count(*) FROM candles
                WHERE provider=? AND minutes=? AND epoch>=? AND epoch<? AND {column}=?""",
                (EV, MINUTES, start, end, price),
            ).fetchone())
        if (h, l, opened, closed, *extrema, count) != _expected_comparison(week):
            raise ArchiveError("Independent SQL extrema check disagrees with the weekly ledger")
    return len(sample)


def _verify_source_archives(directory: Path, imports: list[dict], sample: list) -> dict:
    buckets = defaultdict(list)
    ranges = [(index, int(week.open_at.timestamp()), int(week.close_at.timestamp()))
              for index, week in enumerate(sample)]
    for source in imports:
        source_file = directory / f"evtradelabs-xagusd-m5-{source['year']}.json.gz"
        if not source_file.is_file() or source_file.stat().st_size > MAX_BYTES:
            raise ArchiveError("A pinned original EV/Dukascopy archive is missing or oversized")
        payload = source_file.read_bytes()
        if hashlib.sha256(payload).hexdigest() != source["sha256"]:
            raise ArchiveError("An original EV/Dukascopy archive differs from its recorded import digest")
        first = datetime.fromisoformat(source["firstBarStartUtc"]).timestamp()
        last = datetime.fromisoformat(source["lastBarStartUtc"]).timestamp()
        overlaps = [(i, a, b) for i, a, b in ranges if a <= last and b > first]
        if overlaps:
            try:
                for bar in parse(payload, EV):
                    for index, start, end in overlaps:
                        if start <= bar[0] < end:
                            buckets[index].append(bar)
            except (EOFError, OSError, OverflowError, KeyError, IndexError, TypeError, ValueError, zlib.error):
                raise ArchiveError("A pinned original EV/Dukascopy archive could not be decoded safely") from None
    for index, week in enumerate(sample):
        rows = sorted(set(buckets[index]))  # Exact duplicate source rows are a single bar.
        if not rows or len({row[0] for row in rows}) != len(rows):
            raise ArchiveError("Representative source week is missing or contains conflicting candles")
        high, low = max(row[2] for row in rows), min(row[3] for row in rows)
        high_times = [row[0] for row in rows if row[2] == high]
        low_times = [row[0] for row in rows if row[3] == low]
        if (high, low, rows[0][1], rows[-1][4], high_times[0], high_times[-1], len(high_times),
                low_times[0], low_times[-1], len(low_times), len(rows)) != _expected_comparison(week):
            raise ArchiveError("Independent original-candle check disagrees with the weekly ledger")
    return {"pinnedImportsVerified": len(imports), "sampledWeeksMatchedOriginalCandles": len(sample)}


def analyze(archive: Path, as_of: datetime, *, verify_originals: bool) -> tuple[dict, dict]:
    if str(archive).startswith("\\\\"):
        raise ArchiveError("The archive must be local")
    archive = archive.resolve(strict=True)
    if str(archive).startswith("\\\\"):
        raise ArchiveError("The archive must be local")
    signature = _stable_signature(archive)
    archive_digest = _sha256(archive)
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        source, imports = _validated_imports(db)
        cursor = db.execute(
            """SELECT epoch,o,h,l,c FROM candles WHERE provider=? AND minutes=? AND epoch<=? ORDER BY epoch""",
            (EV, MINUTES, int(as_of.timestamp()) - SECONDS),
        )
        bars = [Bar(_utc(stamp), opened, high, low, closed) for stamp, opened, high, low, closed in cursor]
        if not bars:
            raise ArchiveError("No closed candles are present at the requested UTC cutoff")
        conflicts = [_utc(epoch) for epoch, in db.execute(
            "SELECT DISTINCT epoch FROM quarantined WHERE provider=? AND epoch<=? ORDER BY epoch",
            (EV, int(as_of.timestamp()) - SECONDS),
        )]
        first = datetime.fromisoformat(source["firstBarStartUtc"]).astimezone(NY).date()
        series = Series("XAGUSD", EV, "XAGUSD spot", "bid", MINUTES, "validated_historical_archive",
                        price_unit="USD per troy ounce")
        last = _calendar_through(as_of)
        plans = dukascopy_silver_weeks(first, last, exceptions=dukascopy_silver_holiday_risks(first, last))
        study = build_study(series, bars, plans, as_of, conflicts=conflicts)
        samples = _sample_weeks(study)
        checked = {"sampledWeeksMatchedSql": _verify_sample_sql(db, samples)}
        if verify_originals:
            checked.update(_verify_source_archives(archive.parent, imports, samples))
    if signature != _stable_signature(archive):
        raise ArchiveError("Archive changed during the replay; discard the run")
    regular = [w for w in study.weeks if w.status == "complete" and w.calendar_class == "regular"]
    shortened = [w for w in study.weeks if w.status == "complete" and w.calendar_class == "shortened"]
    evidence = {
        "instrument": "XAGUSD", "barsAtCutoff": len(bars), "candidateWeeks": len(study.weeks),
        "latestClosedBarUtc": (bars[-1].start + timedelta(seconds=SECONDS)).isoformat(),
        "asOfUtc": as_of.isoformat(),
        "completeRegularWeeks": len(regular), "completeShortenedWeeks": len(shortened),
        "latestCompleteRegularWeekEnd": regular[-1].week_end.isoformat() if regular else None,
        "provenanceDigestsVerifiedAgainstOriginals": verify_originals, **checked,
    }
    return {"mode": "private-retrospective-replay", "archiveSha256": archive_digest,
            "source": source, "imports": imports, "eventCoverage": "unavailable for this archived provider cohort",
            "validation": evidence, "study": study.to_dict()}, evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="An existing, closed private Silver SQLite snapshot")
    parser.add_argument("--as-of", required=True, type=parse_as_of, help="Replay cutoff timestamp in UTC")
    parser.add_argument("--output", required=True, type=Path, help="A run directory beneath ignored .secrets/wei-001")
    parser.add_argument("--verify-source-archives", action="store_true",
                        help="Validate pinned neighboring archives and sample original candles, without contacting providers")
    args = parser.parse_args(argv)
    try:
        dest = _private_output(args.output)
        report, evidence = analyze(args.archive, args.as_of, verify_originals=args.verify_source_archives)
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        dest.mkdir(parents=True, exist_ok=True)
        if _private_output(dest) != dest:
            raise ArchiveError("Output directory changed during the replay")
        with (dest / RESULT_FILE).open("x", encoding="utf-8", newline="\n") as file:
            file.write(payload)
    except ArchiveError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, OverflowError, TypeError, ValueError, sqlite3.Error):
        print("Replay blocked: archive, session rules, or private output could not be validated", file=sys.stderr)
        return 1
    print(json.dumps(evidence, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
