from __future__ import annotations

import gzip
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from hbe_v6.wei_calendar import dukascopy_silver_weeks
from silver_candle_store import EV, connect, import_archive
from tools import build_weekly_extremes as cli


class WeeklyExtremesCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.archive = self.root / "private.sqlite3"
        self.original = self.root / "evtradelabs-xagusd-m5-2025.json.gz"
        self.as_of = datetime(2025, 3, 8, tzinfo=timezone.utc)
        self.output = Path(".secrets/wei-001/test-run")

    def import_fixture(self):
        plans = dukascopy_silver_weeks(date(2025, 2, 28), date(2025, 3, 7))
        bars = []
        for plan in plans:
            for session in plan.intervals:
                step = timedelta(minutes=5)
                for offset in range((session.end - session.start) // step):
                    first, last = offset in (0, 3), offset in (2, 5)
                    bars.append({"ts": int((session.start + step * offset).timestamp()),
                                 "o": 11.0, "h": 16.0 if first else 15.0,
                                 "l": 5.0 if last else 6.0, "c": 12.0})
        body = gzip.compress(json.dumps(bars).encode())
        self.original.write_bytes(body)
        with closing(connect(self.archive)) as db:
            import_archive(db, body, EV, "https://evtradelabs.com/api/simulator/data/XAGUSD/M5/2025.json.gz",
                           self.as_of)

    def test_utc_argument_and_calendar_cutoff_are_explicit(self):
        self.assertEqual(cli.parse_as_of("2025-03-07T22:00:00Z").tzinfo, timezone.utc)
        self.assertEqual(cli._calendar_through(cli.parse_as_of("2025-03-10T00:00:00Z")), date(2025, 3, 14))
        self.assertEqual(cli._calendar_through(cli.parse_as_of("2025-03-09T20:00:00Z")), date(2025, 3, 7))
        for raw in ("2025-03-07", "2025-03-07T12:00:00-05:00"):
            with self.assertRaises(cli.argparse.ArgumentTypeError):
                cli.parse_as_of(raw)

    def test_private_evidence_cannot_be_redirected_or_overwritten(self):
        with patch.object(cli, "ROOT", self.root):
            self.assertEqual(cli._private_output(self.output), self.root / self.output)
            with self.assertRaisesRegex(cli.ArchiveError, "ignored"):
                cli._private_output(Path(".secrets/wei-001/../../tracked"))
            destination = self.root / self.output
            destination.mkdir(parents=True)
            (destination / cli.RESULT_FILE).touch()
            with self.assertRaisesRegex(cli.ArchiveError, "already exists"):
                cli._private_output(self.output)

    def test_replay_matches_sql_and_pinned_sources_without_writing_archive(self):
        self.import_fixture()
        original_digest = cli._sha256(self.archive)
        report, evidence = cli.analyze(self.archive, self.as_of, verify_originals=True)
        self.assertEqual(original_digest, cli._sha256(self.archive))
        self.assertEqual(report["archiveSha256"], original_digest)
        self.assertEqual(evidence["completeRegularWeeks"], 2)
        self.assertEqual(evidence["sampledWeeksMatchedSql"], 2)
        self.assertEqual(evidence["sampledWeeksMatchedOriginalCandles"], 2)
        self.assertEqual(evidence["pinnedImportsVerified"], 1)
        self.assertEqual(report["study"]["weeks"][0]["high"]["occurrence_count"], 10)
        self.assertNotIn(str(self.root), json.dumps(report))
        self.original.write_bytes(b"tampered")
        with self.assertRaisesRegex(cli.ArchiveError, "differs"):
            cli.analyze(self.archive, self.as_of, verify_originals=True)

    def test_rejects_unproven_cohort_and_active_database(self):
        self.import_fixture()
        wal = self.archive.with_name(self.archive.name + "-wal")
        wal.touch()
        with self.assertRaisesRegex(cli.ArchiveError, "not a closed SQLite snapshot"):
            cli.analyze(self.archive, self.as_of, verify_originals=False)
        wal.unlink()
        with closing(sqlite3.connect(self.archive)) as db, db:
            db.execute("UPDATE imports SET url='https://similar-example.test/not-the-source'")
        with self.assertRaisesRegex(cli.ArchiveError, "identity"):
            cli.analyze(self.archive, self.as_of, verify_originals=False)

    def test_main_reports_only_counts_and_safe_errors(self):
        self.import_fixture()
        command = ["--archive", str(self.archive), "--as-of", self.as_of.isoformat(),
                   "--output", str(self.output), "--verify-source-archives"]
        with patch.object(cli, "ROOT", self.root), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(command), 0)
        text = out.getvalue()
        self.assertEqual(json.loads(text)["completeRegularWeeks"], 2)
        self.assertNotIn(str(self.archive), text)
        self.assertNotIn("weekly_open", text)
        self.assertTrue((self.root / self.output / cli.RESULT_FILE).is_file())
        with patch.object(cli, "ROOT", self.root), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(command), 1)
        self.assertNotIn(str(self.root), err.getvalue())

    def test_bad_pinned_originals_fail_without_traceback_or_local_path(self):
        self.import_fixture()
        command = ["--archive", str(self.archive), "--as-of", self.as_of.isoformat(),
                   "--output", str(self.output), "--verify-source-archives"]
        malformed = (gzip.compress(b'[{"ts":12}]'), gzip.compress(b'[]')[:8])
        for body in malformed:
            with self.subTest(body=body):
                self.original.write_bytes(body)
                with closing(sqlite3.connect(self.archive)) as db, db:
                    db.execute("UPDATE imports SET digest=?", (hashlib.sha256(body).hexdigest(),))
                with patch.object(cli, "ROOT", self.root), redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(cli.main(command), 1)
                self.assertIn("could not be decoded safely", err.getvalue())
                self.assertNotIn(str(self.root), err.getvalue())
                self.assertFalse((self.root / self.output / cli.RESULT_FILE).exists())


if __name__ == "__main__":
    unittest.main()
