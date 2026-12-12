"""Audit archive gaps and certify weekly spot extremes without interpolating them."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from statistics import median
from zoneinfo import ZoneInfo

from .wei_calendar import NY, WeekPlan, dukascopy_silver_holiday_risks, dukascopy_silver_weeks

UTC = timezone.utc
MINUTE = timedelta(minutes=1)


def _utc(stamp):
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        raise ValueError('Use timezone-aware candle times.')
    return stamp.astimezone(UTC)


def _price(raw):
    if isinstance(raw, bool):
        raise ValueError('Invalid spot price.')
    try:
        value = Decimal(str(raw))
    except InvalidOperation as error:
        raise ValueError('Invalid spot price.') from error
    if not value.is_finite() or not 0 < value < 10**12:
        raise ValueError('Invalid spot price.')
    return value


def _ohlc(values):
    opened, high, low, closed = map(_price, values)
    if low > min(opened, closed) or high < max(opened, closed):
        raise ValueError('Incoherent native candle OHLC.')
    return opened, high, low, closed


@dataclass(frozen=True)
class QuoteIdentity:
    provider: str
    symbol: str
    price_side: str
    instrument: str = 'XAGUSD'
    market: str = 'spot'

    def __post_init__(self):
        if (self.instrument != 'XAGUSD' or self.market != 'spot'
                or self.price_side not in ('bid', 'ask', 'mid', 'last')
                or not self.provider.strip() or not self.symbol.strip()):
            raise ValueError('Explicit provider, XAGUSD spot symbol and quote side required.')


@dataclass(frozen=True)
class NativePeriod:
    """A final, source-native daily/weekly candle evidenced by the acquisition adapter.

    Provide the real provider candle boundaries and a durable evidence reference,
    not a candle rolled up from the same partially observed intraday archive.
    """

    identity: QuoteIdentity
    kind: str
    start: datetime
    end: datetime
    ohlc: tuple
    provenance: str
    final: bool

    def __post_init__(self):
        start, end = _utc(self.start), _utc(self.end)
        if (self.kind not in ('daily', 'weekly') or start >= end
                or not isinstance(self.provenance, str) or not self.provenance.strip()
                or type(self.final) is not bool):
            raise ValueError('Native candle period or acquisition provenance is invalid.')
        object.__setattr__(self, 'start', start)
        object.__setattr__(self, 'end', end)
        object.__setattr__(self, 'ohlc', _ohlc(self.ohlc))


def _slot_plan(plan, resolution):
    slots = {}
    dates = defaultdict(list)
    for part in plan.intervals:
        if (part.end - part.start) % resolution:
            raise ValueError('Confirmed intervals cannot be covered with the supplied candle cadence.')
        dates[part.trading_date].append(part)
        for i in range((part.end - part.start) // resolution):
            slots[part.start + i * resolution] = part.trading_date
    day_boundaries = {(parts[0].start, parts[-1].end): key for key, parts in dates.items()}
    return slots, day_boundaries


def _confirmed_side(price, index, found, unresolved, native_daily, slots, resolution):
    witness = sorted(stamp for stamp, candle in found.items() if candle[index] == price)
    maybe = sorted(stamp for stamp in unresolved
                   if slots[stamp] not in native_daily or native_daily[slots[stamp]].ohlc[index] == price)
    result = {
        'confirmed_price': str(price), 'witness_count': len(witness),
        'witness_candle_open_times_utc': [stamp.isoformat() for stamp in witness],
        'possible_unobserved_equal_candles': len(maybe),
        'first_observed_utc': witness[0].isoformat() if witness else None,
        'last_observed_utc': witness[-1].isoformat() if witness else None,
        'first_verified_utc': None, 'last_verified_utc': None,
        'first_hour_bucket_utc': None, 'last_hour_bucket_utc': None,
    }
    if not witness:
        result['status'] = 'native_price_has_no_matching_intraday_witness'
        return result
    result['status'] = 'equal_occurrence_unresolved' if maybe else 'all_occurrences_verified'
    for role, stamp, choose in (('first', witness[0], min), ('last', witness[-1], max)):
        extreme_bound = choose((stamp, *maybe))
        if stamp == extreme_bound:
            result[f'{role}_verified_utc'] = stamp.isoformat()
        left, right = sorted((extreme_bound, stamp))
        hour = left.replace(minute=0, second=0, microsecond=0)
        if right + resolution <= hour + timedelta(hours=1):
            result[f'{role}_hour_bucket_utc'] = hour.isoformat()
    return result


def _coherent_with_available_bars(native, expected_starts, found):
    known = [found[start] for start in expected_starts if start in found]
    if expected_starts[0] in found and found[expected_starts[0]][0] != native.ohlc[0]:
        return False
    if expected_starts[-1] in found and found[expected_starts[-1]][3] != native.ohlc[3]:
        return False
    if any(bar[1] > native.ohlc[1] or bar[2] < native.ohlc[2] for bar in known):
        return False
    return len(known) != len(expected_starts) or (max(b[1] for b in known), min(b[2] for b in known)) == native.ohlc[1:3]


def certify_week_extremes(
    *, identity: QuoteIdentity, plan: WeekPlan, schedule_identity: QuoteIdentity,
    observed: Mapping[datetime, tuple], as_of: datetime, weekly: NativePeriod | None = None,
    daily: Iterable[NativePeriod] = (), conflicts: Iterable[datetime] = (), resolution_minutes: int = 1,
) -> dict:
    """Certify only a confirmed same-feed calendar plus full bars or native price bounds.

    A final W candle caps the possible price; it does not prove first/last timing.
    An absent slot may still tie the extreme unless an aligned final D candle
    bounds that day strictly away from it. Report a bound on the first/last hour
    if useful, but never promote a week with possible equal unseen quotes.
    """
    cutoff = _utc(as_of)
    if schedule_identity != identity or plan.status == 'unverified' or not plan.intervals:
        return {'status': 'unverified_same_feed_week_schedule', 'eligible': False}
    if type(resolution_minutes) is not int or resolution_minutes not in (1, 5, 15, 30, 60):
        raise ValueError('Need a supported native candle cadence.')
    first = plan.intervals[0].start
    last = plan.scheduled_close or plan.intervals[-1].end
    if last > cutoff:
        return {'status': 'week_not_closed', 'eligible': False}
    step = timedelta(minutes=resolution_minutes)
    slots, day_boundaries = _slot_plan(plan, step)
    found = {_utc(key): _ohlc(values) for key, values in observed.items()}
    if set(found).difference(slots):
        return {'status': 'observations_outside_confirmed_session', 'eligible': False}
    for stamp in conflicts:
        found.pop(_utc(stamp), None)
    if any(stamp + step > cutoff for stamp in found):
        return {'status': 'observed_bars_not_final', 'eligible': False}
    unresolved = set(slots).difference(found)
    common = {'expected_bars': len(slots), 'observed_bars': len(found), 'missing_or_conflicting_bars': len(unresolved)}
    native_daily = {}
    if weekly is not None:
        if (not weekly.final or weekly.identity != identity or weekly.kind != 'weekly'
                or (weekly.start, weekly.end) != (first, last)):
            return {'status': 'native_week_identity_or_boundary_mismatch', 'eligible': False} | common
        top, bottom = weekly.ohlc[1:3]
        if not _coherent_with_available_bars(weekly, tuple(slots), found):
            return {'status': 'intraday_contradicts_native_week', 'eligible': False} | common
        for item in daily:
            bounds = (item.start, item.end)
            if (not item.final or item.kind != 'daily' or item.identity != identity or bounds not in day_boundaries
                    or day_boundaries[bounds] in native_daily or item.ohlc[1] > top or item.ohlc[2] < bottom):
                return {'status': 'native_day_identity_boundary_or_range_mismatch', 'eligible': False} | common
            native_daily[day_boundaries[bounds]] = item
        for day, candle in native_daily.items():
            day_starts = tuple(stamp for stamp, key in slots.items() if key == day)
            if not _coherent_with_available_bars(candle, day_starts, found):
                return {'status': 'intraday_contradicts_native_day', 'eligible': False} | common
    elif unresolved:
        return {'status': 'missing_bars_without_same_feed_native_week', 'eligible': False} | common
    else:
        top, bottom = max(bar[1] for bar in found.values()), min(bar[2] for bar in found.values())

    high_info = _confirmed_side(top, 1, found, unresolved, native_daily, slots, step)
    low_info = _confirmed_side(bottom, 2, found, unresolved, native_daily, slots, step)
    qualified = high_info['status'] == low_info['status'] == 'all_occurrences_verified'
    return common | {
        'status': ('verified_full_intraday_grid' if not unresolved else 'verified_native_week_with_daily_bounds')
        if qualified else 'native_week_prices_confirmed_timing_unresolved',
        'eligible': qualified, 'calendar_status': plan.status,
        'calendar_source': plan.calendar_source, 'source_weekly': weekly.provenance if weekly else None,
        'source_daily': {day.isoformat(): candle.provenance for day, candle in native_daily.items()},
        'high': high_info, 'low': low_info,
    }


def _stamp(epoch, zone=UTC):
    return datetime.fromtimestamp(epoch, zone)


def _segments(cells):
    """Consolidate neighboring minute-starts only when their reasons agree."""
    spans = []
    first = end = None
    old = None
    for epoch, label in cells:
        if end == epoch and old == label:
            end += 60
            continue
        if first is not None:
            spans.append({'from_utc': _stamp(first).isoformat(), 'until_utc': _stamp(end).isoformat(),
                          'minute_count': (end - first) // 60, 'cause': old[0],
                          'vendor_report_has_no_observed_ticks_for_entire_minute': old[1]})
        first, end, old = epoch, epoch + 60, label
    if first is not None:
        spans.append({'from_utc': _stamp(first).isoformat(), 'until_utc': _stamp(end).isoformat(),
                      'minute_count': (end - first) // 60, 'cause': old[0],
                      'vendor_report_has_no_observed_ticks_for_entire_minute': old[1]})
    return spans


def _archive_month(epoch):
    return _stamp(epoch, timezone(-timedelta(hours=5))).strftime('%Y%m')


def _observed_sensitivity(included, excluded, quotes, *, high):
    if not included or not excluded:
        return 'not_observable'
    idx, extremum = (1, max) if high else (2, min)
    inside = extremum(quotes[t][idx] for t in included)
    outside = extremum(quotes[t][idx] for t in excluded)
    if outside == inside:
        return 'observed_extreme_price_repeated_outside_reference_window'
    moved = outside > inside if high else outside < inside
    if moved:
        return 'more_extreme_observed_outside_reference_window'
    return 'no_change_in_nearby_archived_prices'


def audit_release_clock(*, quotes: Mapping[int, tuple], release_markers: Iterable[tuple[str, datetime]],
                        as_of: datetime) -> dict:
    """Compare released-news response windows, never retimestamp archived candles.

    Each timing marker is sourced separately from market data. Price movement
    is only a clock-consistency diagnostic; it does not prove event causation
    or independently verify a candle's chart timestamp.
    """
    cutoff = _utc(as_of)
    summer = ZoneInfo('Europe/London')

    def probe(at):
        epoch = int(at.timestamp())
        minute_ranges = [quotes[epoch + i * 60][1] - quotes[epoch + i * 60][2] for i in range(3)
                         if epoch + i * 60 in quotes]
        prior_ranges = [quotes[epoch - i * 60][1] - quotes[epoch - i * 60][2] for i in range(5, 35)
                        if epoch - i * 60 in quotes]
        if len(minute_ranges) < 2 or len(prior_ranges) < 15 or (reference := median(prior_ranges)) <= 0:
            return None
        return round(max(minute_ranges) / reference, 4)

    rows, seen = [], set()
    groups = defaultdict(Counter)
    for event, stamp in release_markers:
        release = _utc(stamp)
        if release in seen or release.second or release.microsecond:
            raise ValueError('Independent release markers must be unique and minute-aligned.')
        seen.add(release)
        if release + timedelta(hours=1, minutes=3) > cutoff:
            continue
        early, same, late = [probe(release + timedelta(hours=offset)) for offset in (-1, 0, 1)]
        larger = ('unobservable' if same is None or late is None else 'tied' if same == late
                  else 'reported_release_time' if same > late else 'one_hour_later')
        regime = 'europe_daylight_period' if release.astimezone(summer).dst() else 'europe_standard_period'
        groups[regime][larger] += 1
        rows.append({'event': event, 'scheduled_release_time_et': release.astimezone(NY).isoformat(),
                     'reference_clock_season': regime, 'activity_ratio_one_hour_earlier': early,
                     'activity_ratio_at_release': same, 'activity_ratio_one_hour_later': late,
                     'greater_of_release_and_later': larger})
    return {'metric': 'Largest of three opening-minute ranges / median observed ranges 5–34 min beforehand; '
                      'requires at least 2 response and 15 prior observations.',
            'limitation': 'Activity timing is a cross-check, not causality, chart parity, or authority to shift the archive.',
            'groups': {regime: dict(rows) for regime, rows in groups.items()}, 'events': rows}


def compare_qualified_fxopen_overlap(*, gap_ledger, histdata_quotes, hourly, daily, weekly):
    """Cross-check a bounded HistData challenger, not a combined price or timing cohort.

    FXOpen rows are flattened native UTC OHLC arrays validated by the capture
    loader. Require per-week parity with native daily *and* weekly candles
    before comparison with the additional source. Screen for dense HistData
    hours without conflicts outside the clock-anomalous daylight period.
    """
    clock_detection = gap_ledger['release_clock_diagnostic']['groups']
    daylight = clock_detection['europe_daylight_period']
    if not daylight.get('one_hour_later'):
        raise ValueError('This diagnostic requires the supported clock-anomaly screen.')
    calendar_zone = ZoneInfo('Europe/London')
    aggregate = lambda rows: (rows[0][1], max(q[2] for q in rows), min(q[3] for q in rows), rows[-1][4])
    h = sorted(hourly)
    d = sorted(daily)
    native = {int(r[0]): tuple(r[1:5]) for r in weekly}
    native_parity_count = 0
    summary = {'high': Counter(), 'low': Counter()}
    compared = []
    for week in gap_ledger['weeks']:
        stamps = [_utc(datetime.fromisoformat(week[key])) for key in ('start_utc', 'reference_close_utc')]
        left, right = (int(s.timestamp()) for s in stamps)
        day = date.fromisoformat(week['week_end_date_et'])
        sunday = day - timedelta(days=5)
        a = int(datetime(sunday.year, sunday.month, sunday.day, tzinfo=UTC).timestamp())
        b = a + 7 * 86400
        hours = [q for q in h if a <= q[0] < b and q[0] + 3600 <= right]
        days = [q for q in d if a <= q[0] < b]
        native_week = native.get(a)
        if not hours or not days or not native_week or aggregate(hours) != native_week or aggregate(days) != native_week:
            continue
        native_parity_count += 1
        if (any(bool(stamp.astimezone(calendar_zone).dst()) for stamp in stamps)
                or week['gap_reason_counts'].get('conflicting_or_invalid_quote_quarantined')):
            continue
        challenge = []
        valid_hours = 0
        # The HistData gap ledger intentionally records exact reference intervals even on holiday-risk weeks.
        for part in week['session_audit']:
            first, end = (int(_utc(datetime.fromisoformat(part[key])).timestamp()) for key in ('start_utc', 'end_utc'))
            for hour in range(first, end, 3600):
                found = [t for t in range(hour, min(hour + 3600, end), 60) if t in histdata_quotes]
                if len(found) >= 45:
                    valid_hours += 1
                challenge.extend(found)
        if valid_hours != 115 or not challenge:
            continue
        details = {'week_end_date_et': day.isoformat()}
        for side, idx, fn in (('high', 2, max), ('low', 3, min)):
            fx_stamp = fn(hours, key=lambda q: q[idx])[0]
            hist_stamp = fn(challenge, key=lambda q: histdata_quotes[q][idx - 1])
            fx_local = _stamp(fx_stamp, NY)
            hist_local = _stamp(hist_stamp, NY).replace(minute=0, second=0, microsecond=0)
            delta = int((_utc(fx_local) - _utc(hist_local)).total_seconds() // 3600)
            summary[side]['exact_hour'] += delta == 0
            summary[side]['same_eastern_day'] += fx_local.date() == hist_local.date()
            details[side] = {'same_hour': delta == 0, 'same_day': fx_local.date() == hist_local.date(),
                             'hour_delta_fxopen_minus_histdata': delta}
        compared.append(details)
    return {'independent_calculation_native_parity_week_count': native_parity_count,
            'observed_only_cross_source_weeks': len(compared),
            'minimum_histdata_minutes_in_every_reference_hour': 45, 'expected_reference_hours': 115,
            'summary': {side: dict(value) for side, value in summary.items()}, 'cases': compared,
            'caveat': 'HistData weeks are an incomplete, distinct-source spot bid challenger. '
                      'Neither the partial archive nor the clock screen certifies the FXOpen cohort as matching another full-year feed.'}


def audit_reference_gaps(*, identity: QuoteIdentity, quotes: Mapping[int, tuple], conflicts: Iterable[int],
                         source_months: Mapping[str, Mapping], as_of: datetime, weeks: int = 52,
                         vendor_tick_gap_bounds: Iterable[tuple[datetime, datetime]] = ()) -> dict:
    """Audit exactly N latest completed reference weeks, with no inferred provider closures."""
    cutoff = _utc(as_of)
    if not 1 <= weeks <= 520:
        raise ValueError('Week count must be between 1 and 520.')
    today = cutoff.astimezone(NY).date()
    last_week_end = today + timedelta(days=4 - today.weekday())
    final_plan, = dukascopy_silver_weeks(last_week_end, last_week_end)
    if final_plan.intervals[-1].end > cutoff:
        last_week_end -= timedelta(weeks=1)
    first_week_end = last_week_end - timedelta(weeks=weeks - 1)
    baseline = dukascopy_silver_weeks(first_week_end, last_week_end)
    risk_by_week = {p.week_end: p for p in dukascopy_silver_holiday_risks(first_week_end, last_week_end)}
    closed_minute = int(cutoff.timestamp()) - 60
    bad_minutes = {epoch for epoch in conflicts if epoch <= closed_minute}
    seen = {epoch for epoch in quotes if epoch <= closed_minute and epoch not in bad_minutes}
    span_by_month = defaultdict(list)
    for minute in seen | bad_minutes:
        span_by_month[_archive_month(minute)].append(minute)
    extent = {month: (min(minutes), max(minutes)) for month, minutes in span_by_month.items()}
    reported = sorted((_utc(start).timestamp(), _utc(end).timestamp()) for start, end in vendor_tick_gap_bounds)
    if (any(end <= start for start, end in reported)
            or any(previous[1] > current[0] for previous, current in zip(reported, reported[1:]))):
        raise ValueError('Provider status-report gap intervals cannot overlap.')
    gap_starts = tuple(start for start, _ in reported)

    def vendor_no_ticks(epoch):
        j = bisect_right(gap_starts, epoch) - 1
        # Start of the published gap is an observed tick, not proof that whole minute was empty.
        return j >= 0 and reported[j][0] < epoch and epoch + 60 <= reported[j][1]

    def absence(epoch):
        if epoch in bad_minutes:
            return 'conflicting_or_invalid_quote_quarantined'
        month = _archive_month(epoch)
        if month not in source_months:
            return 'source_month_not_available'
        bounds = extent.get(month)
        if not bounds or not bounds[0] <= epoch <= bounds[1]:
            return 'outside_observed_span_of_archived_month'
        return 'no_quote_in_archive_within_observed_month_span'

    output = []
    all_reasons = Counter()
    all_status_supported = 0
    for plan in baseline:
        parts, all_expected = [], set()
        week_reasons = Counter()
        status_supported = 0
        for segment in plan.intervals:
            starts = range(int(segment.start.timestamp()), int(segment.end.timestamp()), 60)
            all_expected.update(starts)
            archived = [epoch for epoch in starts if epoch in seen]
            gaps = [(epoch, (absence(epoch), epoch not in bad_minutes and vendor_no_ticks(epoch)))
                    for epoch in starts if epoch not in seen]
            week_reasons.update(why for _, (why, _) in gaps)
            supported = sum(covered for _, (_, covered) in gaps)
            status_supported += supported
            parts.append({'trading_date_et': segment.trading_date.isoformat(), 'start_utc': segment.start.isoformat(),
                          'end_utc': segment.end.isoformat(), 'status': 'present_with_gaps' if archived and gaps
                          else 'present_all_reference_minutes' if archived else 'not_observed',
                          'observed_quote_minutes': len(archived), 'expected_reference_minutes': len(starts),
                          'observed_first_utc': _stamp(archived[0]).isoformat() if archived else None,
                          'observed_last_utc': _stamp(archived[-1]).isoformat() if archived else None,
                          'conflicts': sum(why == 'conflicting_or_invalid_quote_quarantined' for _, (why, _) in gaps),
                          'vendor_reported_tick_gap_minutes': supported,
                          'dates_with_missing_quote_intervals_et': sorted({_stamp(e, NY).date().isoformat() for e, _ in gaps}),
                          'missing_spans': _segments(gaps)})
        first, last = (int(plan.intervals[0].start.timestamp()), int(plan.intervals[-1].end.timestamp()))
        extra = [epoch for epoch in range(first, last, 60) if epoch not in all_expected and epoch in seen]
        edge = [epoch for a, b in ((first - 7200, first), (last, last + 7200))
                for epoch in range(a, b, 60) if epoch in seen]
        included = all_expected.intersection(seen)
        risk = risk_by_week.get(plan.week_end)
        all_reasons.update(week_reasons)
        all_status_supported += status_supported
        missing = sum(week_reasons.values())
        archived_count = len(all_expected) - missing
        output.append({'week_end_date_et': plan.week_end.isoformat(), 'start_utc': _stamp(first).isoformat(),
                       'reference_close_utc': _stamp(last).isoformat(), 'reference_sessions': len(parts),
                       'observed_reference_sessions': sum(s['observed_quote_minutes'] > 0 for s in parts),
                       'observed_reference_bars': archived_count, 'missing_reference_bars': missing,
                       'gap_reason_counts': dict(week_reasons), 'session_audit': parts,
                       'vendor_reported_tick_gap_minutes': status_supported,
                       'observed_maintenance_bars_outside_reference_intervals': len(extra),
                       'outside_reference_spans': _segments((epoch, ('observed_outside_reference_schedule', False))
                                                            for epoch in extra),
                       'nearby_outside_reference_boundary_bars': len(edge),
                       'nearby_outside_reference_boundary_spans': _segments(
                           (epoch, ('within_two_hours_of_reference_open_or_close', False)) for epoch in edge),
                       'outside_window_price_sensitivity': {
                           'high': _observed_sensitivity(included, extra + edge, quotes, high=True),
                           'low': _observed_sensitivity(included, extra + edge, quotes, high=False)},
                       'holiday_risk_only_not_source_closure': risk.calendar_source if risk else None,
                       'status': 'reference_coverage_incomplete' if missing else 'source_schedule_not_verified',
                       'qualification_reasons': [*(['No valid contemporaneous quote in one or more reference slots.'] if missing else []),
                                                 'Selected venue reference hours are not confirmed HistData hours.',
                                                 'No matching same-feed final native weekly/daily evidence was supplied.'],
                       'recovery': ('Acquire the missing source month or independently authorized complete spot cohort.'
                                    if 'source_month_not_available' in week_reasons
                                    else 'Verify source trade/maintenance hours and supply an authoritative same-feed weekly '
                                         'candle with same-feed native daily bounds or complete underlying candles.')})
    return {'schema': 'harmonexus.wei.silver.gaps.v1', 'instrument': identity.instrument,
            'provider': identity.provider, 'provider_symbol': identity.symbol, 'price_side': identity.price_side,
            'as_of_utc': cutoff.isoformat(), 'reference_notice': (
                'This is the Dukascopy regular-session grid used in WEI-002, not an authoritative HistData calendar. '
                'Missing minutes are not inferred closures; scheduled maintenance gaps are outside this reference grid. '
                'A vendor-reported gap in observed ticks does not establish a closure or independently certify prices.'),
            'archive_months': dict(sorted(source_months.items())),
            'first_week_ends_et': first_week_end.isoformat(), 'last_week_ends_et': last_week_end.isoformat(),
            'first_week_open_et': _stamp(int(baseline[0].intervals[0].start.timestamp()), NY).isoformat(),
            'last_week_close_et': _stamp(int(baseline[-1].intervals[-1].end.timestamp()), NY).isoformat(),
            'week_count': weeks, 'qualified_weeks': 0, 'gap_reason_counts': dict(all_reasons),
            'vendor_reported_tick_gap_minutes': all_status_supported,
            'vendor_tick_gap_spans_supplied': len(reported), 'weeks': output,
            'outside_window_price_sensitivity_weeks': {side: dict(Counter(
                row['outside_window_price_sensitivity'][side] for row in output)) for side in ('high', 'low')}}
