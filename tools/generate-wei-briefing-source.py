"""Generate a bounded, derived-only Apps Script bridge from the V6 research publication."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys


SOURCE = Path(__file__).resolve().parents[1] / 'src' / '31_WeeklyExtremePublication.gs'
UTC = timezone.utc
HOUR = timedelta(hours=1)


def generate(canonical_root):
    sys.path.insert(0, str(canonical_root.resolve(strict=True)))
    from hbe_v6.wei_publication import (
        EASTERN, PUBLICATION, WINDOW_MAX_AGE_DAYS, briefing_lines, load_publication,
        selected_period, timestamp,
    )

    packet = load_publication()
    published = timestamp(packet.get('as_of_utc'))
    silver = packet.get('instruments', {}).get('XAGUSD')
    if published is None or not silver or PUBLICATION.stat().st_size > 10_000_000:
        raise ValueError('No valid canonical Silver publication found.')
    starts = published.astimezone(UTC)
    period = selected_period(silver)
    latest = date.fromisoformat(period['last_week'])
    freshness_end = datetime.combine(latest + timedelta(days=WINDOW_MAX_AGE_DAYS + 1), time.min, EASTERN)
    expires = min(starts + timedelta(days=15), freshness_end.astimezone(UTC))
    if expires <= starts:
        raise ValueError('The canonical Silver publication lease has expired.')

    # Existing canonical watches move on hour boundaries; scheduled catalysts can move off the hour.
    # This records changes in the canonical renderer, with no independent investment/timing calculation.
    clocks = {starts}
    hour = starts.replace(minute=0, second=0, microsecond=0) + HOUR
    while hour < expires:
        clocks.add(hour)
        hour += HOUR
    for row in packet.get('catalysts', ()):
        at, verified = timestamp(row.get('scheduled_at')), timestamp(row.get('verified_at'))
        for clock in (at, at - timedelta(days=15) if at else None, verified):
            if clock and starts < clock < expires:
                clocks.add(clock.astimezone(UTC))

    intervals = []
    for clock in sorted(clocks):
        lines = briefing_lines(as_of=clock)
        if len(lines) not in (2, 3, 4) or any(len(line) > 155 for line in lines):
            raise ValueError('Invalid canonical Silver briefing projection.')
        if not intervals or intervals[-1][1] != lines:
            intervals.append((clock.isoformat(), lines))
    if len(intervals) > 80:
        raise ValueError('The Silver projection exceeds the release interval limit.')
    release = {
        'schema': 'harmonexus.wei.briefing-source.v1', 'symbol': 'XAGUSD',
        'publication_sha256': hashlib.sha256(PUBLICATION.read_bytes()).hexdigest(),
        'starts_at_utc': starts.isoformat(), 'expires_at_utc': expires.isoformat(), 'intervals': intervals,
    }
    return ('// Generated from the canonical V6 WEI publication. Do not edit; no raw data or delivery controls.\n'
            'const HX_WEI_EXECUTIVE_PROJECTION_ = ' + json.dumps(release, ensure_ascii=True, separators=(',', ':')) + ';\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--canonical-root', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--write', action='store_true', help='Update only the generated release module.')
    mode.add_argument('--check', action='store_true', help='Fail on any diff from the canonical derivation.')
    args = parser.parse_args(argv)
    try:
        generated = generate(args.canonical_root)
        if args.write:
            SOURCE.write_text(generated, encoding='ascii', newline='\n')
        elif args.check:
            if SOURCE.read_text(encoding='ascii') != generated:
                raise ValueError('The checked-in WEI source no longer matches the canonical publication.')
            print('Checked canonical Silver briefing source parity.')
        else:
            print(generated, end='')
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        print('Could not derive the exact bounded WEI source from the supplied canonical V6 checkout.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
