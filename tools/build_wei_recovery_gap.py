"""Write a private HistData gap audit from previously acquired, pinned XAGUSD files."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile
from zlib import error as compression_error


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_recovery import QuoteIdentity, audit_reference_gaps, audit_release_clock, compare_qualified_fxopen_overlap
from silver_candle_store import HISTDATA, HISTDATA_EST
from tools.build_wei_silver_intelligence import _INPUT_NAME, _histdata
from tools.fetch_wei_fxopen import FIELDS, GROUP, MAX_BYTES, SYMBOL, _history_uri, verify_history


_GAP_LINE = re.compile(r'^Gap of \d+s found between (\d{14}) and (\d{14})\.$')


def _parse_status(lines):
    gaps = []
    for row in lines:
        if not row.startswith('Gap of '):
            continue
        parsed = _GAP_LINE.fullmatch(row)
        if not parsed:
            raise ValueError('Unexpected HistData status report gap format.')
        start, end = (datetime.strptime(ts, '%Y%m%d%H%M%S').replace(tzinfo=HISTDATA_EST) for ts in parsed.groups())
        gaps.append((start, end))
    return gaps


def _vendor_status_reports(directories, by_month):
    """Read bounded status reports already packaged in authenticated monthly ZIPs."""
    gaps, scanned = [], set()
    for root in directories:
        for path in root.glob('histdata-xagusd-m1-*.zip'):
            match = _INPUT_NAME.fullmatch(path.name)
            if match is None:
                continue
            month, _ = match.groups()
            if month in scanned or month not in by_month:
                continue
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != by_month[month]['sha256']:
                    raise ValueError('Pinned ZIP bytes changed before status extraction.')
                stream.seek(0)
                with ZipFile(stream) as archive:
                    member_name = f'DAT_ASCII_XAGUSD_M1_{month}.txt'
                    try:
                        member = archive.getinfo(member_name)
                    except KeyError:
                        continue
                    if member.file_size > 250_000:
                        raise ValueError('Archive status report exceeds its bounded size.')
                    content = archive.read(member)
            found = _parse_status(content.decode('ascii').splitlines())
            gaps.extend(found)
            by_month[month]['official_status_report_sha256'] = hashlib.sha256(content).hexdigest()
            by_month[month]['official_reported_tick_gap_count'] = len(found)
            scanned.add(month)
    return gaps


def _clock_markers(path):
    if path.stat().st_size > 100_000:
        raise ValueError('Official event markers file is oversized.')
    data = json.loads(path.read_text(encoding='utf-8'))
    source = urlsplit(data['source'])
    if source.scheme != 'https' or source.netloc not in ('www.bls.gov', 'bls.gov') or source.query or source.fragment:
        raise ValueError('Clock marker evidence must use a verified BLS schedule reference.')
    return data['source'], [(str(row['event']), datetime.fromisoformat(row['time_et'])) for row in data['releases']]


def _fxopen(path, cutoff):
    base = ROOT / '.secrets' / 'wei-002' / 'fxopen'
    if (base.resolve() != base or not path.resolve().is_relative_to(base)
            or path.is_symlink() or path.stat().st_size > MAX_BYTES):
        raise ValueError('Use the private hash-pinned FXOpen provider capture.')
    content = path.read_bytes()
    manifest = json.loads(content)
    records = manifest['files']
    if (manifest.get('schema') != 'harmonexus.wei.fxopen.capture.v1' or len(records) > 50
            or manifest.get('provider') != GROUP or manifest.get('symbol') != SYMBOL or manifest.get('quote_side') != 'bid'):
        raise ValueError('FXOpen capture provenance does not meet the same-feed cohort contract.')
    bars = {res: [] for res in ('60', '1D', '1W')}
    for record in records:
        resolution = record.get('resolution')
        if resolution is None:
            continue
        filename = record['file']
        here = path.parent / filename
        first = date.fromisoformat(record['request_from_utc_date'])
        until = date.fromisoformat(record['request_until_utc_date_exclusive'])
        if (resolution not in bars or Path(filename).name != filename or here.is_symlink()
                or not here.resolve().is_relative_to(base) or here.stat().st_size > MAX_BYTES
                or record['url'] != _history_uri(resolution, first, until)):
            raise ValueError('Invalid native provider capture reference.')
        payload = here.read_bytes()
        if hashlib.sha256(payload).hexdigest() != record['sha256']:
            raise ValueError('FXOpen raw snapshot fails its recorded hash.')
        verify_history(payload, resolution, first, until)
        fields = json.loads(payload)
        bars[resolution].extend(row for row in zip(*(fields[k] for k in FIELDS[:-1])) if row[0] <= cutoff.timestamp())
    if any(not rows or len({r[0] for r in rows}) != len(rows) for rows in bars.values()):
        raise ValueError('Provider capture is missing native cadence or has repeat candles.')
    return bars, hashlib.sha256(content).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--histdata', type=Path, action='append', required=True)
    parser.add_argument('--as-of', required=True, help='Explicit offset-aware time, using the market close convention.')
    parser.add_argument('--clock-markers', type=Path, help='Optional observed BLS release timestamps for clock diagnostics.')
    parser.add_argument('--compare-fxopen-capture', type=Path, help='Optional private FXOpen bid H1/D1/W1 capture manifest.')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        private = ROOT / '.secrets' / 'wei-002'
        target = args.output.resolve()
        if private.resolve() != private or not target.is_relative_to(private) or target.suffix.lower() != '.json':
            raise ValueError('Choose a local JSON output path under ignored .secrets/wei-002.')
        if target.exists() or target.is_symlink():
            raise ValueError('Existing private evidence cannot be overwritten.')
        quotes, conflicts, provenance = _histdata(args.histdata)
        status_gaps = _vendor_status_reports(args.histdata, provenance)
        identity = QuoteIdentity(HISTDATA, 'XAGUSD', 'bid')
        as_of = datetime.fromisoformat(args.as_of)
        report = audit_reference_gaps(identity=identity, quotes=quotes, conflicts=conflicts,
                                      source_months=provenance, vendor_tick_gap_bounds=status_gaps,
                                      as_of=as_of)
        if args.clock_markers:
            official, releases = _clock_markers(args.clock_markers)
            report['release_clock_diagnostic'] = audit_release_clock(quotes=quotes, release_markers=releases, as_of=as_of)
            report['release_clock_diagnostic']['official_source'] = official
        if args.compare_fxopen_capture:
            if not args.clock_markers:
                raise ValueError('Cross-source overlap comparison requires the clock-anomaly diagnostic.')
            bars, digest = _fxopen(args.compare_fxopen_capture, as_of)
            report['separate_source_comparison'] = compare_qualified_fxopen_overlap(
                gap_ledger=report, histdata_quotes=quotes, hourly=bars['60'], daily=bars['1D'], weekly=bars['1W'])
            report['separate_source_comparison']['fxopen_capture_sha256'] = digest
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != target:
            raise ValueError('Output path changed during audit.')
        with target.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(report, stream, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            stream.write('\n')
        print(json.dumps({key: report[key] for key in ('first_week_open_et', 'last_week_close_et', 'week_count',
                                                        'qualified_weeks', 'gap_reason_counts',
                                                        'vendor_reported_tick_gap_minutes',
                                                        'vendor_tick_gap_spans_supplied',
                                                        'outside_window_price_sensitivity_weeks')}
                         | {'release_clock_groups': report.get('release_clock_diagnostic', {}).get('groups'),
                            'separate_source_overlap_weeks': report.get('separate_source_comparison', {}).get('observed_only_cross_source_weeks')}))
    except (ValueError, OSError, TypeError, IndexError, KeyError, EOFError, OverflowError, BadZipFile, compression_error):
        print('Gap audit stopped: private paths, pinned archives, or timestamp could not be validated.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
