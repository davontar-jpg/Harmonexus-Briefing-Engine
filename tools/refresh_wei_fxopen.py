"""One bounded archival refresh for the last 52 closed FXOpen Silver weeks; no scheduler registration."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hbe_v6.wei_fxopen import last_closed_friday
from hbe_v6.wei_silver_intelligence import _stamp
from tools.build_wei_fxopen_intelligence import build
from tools.fetch_wei_fxopen import PRIVATE, SnapshotError, snapshot


def capture_dates(as_of):
    closed = last_closed_friday(as_of)
    return closed - timedelta(weeks=51, days=5), closed + timedelta(days=1)


def refresh(as_of):
    first, until = capture_dates(as_of)
    tag = f'{first:%Y%m%d}-{until:%Y%m%d}'
    raw_dir = PRIVATE / f'rolling-{tag}'
    capture = snapshot(first, until, raw_dir)
    manifest = ROOT / raw_dir / capture['manifest']
    report = build(manifest, as_of)
    output_dir = ROOT / '.secrets' / 'wei-002' / 'weekly-packets'
    if output_dir.resolve() != output_dir:
        raise ValueError('Private checkout path redirects are not supported.')
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {'schema': 'harmonexus.wei.silver.weekly-refresh.v2', 'as_of_utc': report['as_of_utc'],
              'capture_sha256': report['capture_sha256'], 'coverage': report['target_coverage'],
              'operator_view': report['operator_view'], 'private_verified_ledger': report['private_verified_ledger']}
    target = output_dir / f'fxopen-closed-{last_closed_friday(as_of)}-v2.json'
    if target.resolve() != target or target.is_symlink():
        raise ValueError('Private weekly packet destination redirects are not supported.')
    if target.exists():
        if not target.is_file() or target.stat().st_size > 28_000_000:
            raise ValueError('Previously written packet is not a bounded regular file.')
        saved = json.loads(target.read_text(encoding='utf-8'))
        if any(saved.get(k) != result[k] for k in ('schema', 'capture_sha256', 'coverage')):
            raise ValueError('Previously written daily packet disagrees; nothing was overwritten.')
        return {'closed_week': last_closed_friday(as_of).isoformat(), 'verified_weeks': 52, 'wrote_new_packet': False}
    serialized = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    with target.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(serialized)
    return {'closed_week': last_closed_friday(as_of).isoformat(), 'verified_weeks': 52, 'wrote_new_packet': True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--as-of', type=_stamp, help='Optional timezone-aware evaluation cutoff.')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(refresh(args.as_of or datetime.now(timezone.utc)), sort_keys=True))
    except SnapshotError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        print('No FXOpen packet published: review native quote coverage, holiday calendar, and capture parity.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
