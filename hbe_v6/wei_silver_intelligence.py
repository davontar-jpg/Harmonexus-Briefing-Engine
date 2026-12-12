"""WEI-002: descriptive Silver timing, distinct denominators, and chronological checks."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import cached_property
from math import isfinite
from statistics import median

from .weekly_extremes import EASTERN


DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
HORIZONS = (13, 26, 52, 104, 156, 260)
MIN_SCREEN_WEEKS = 26
_DAY = timedelta(days=1)


def _stamp(value):
    value = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Source evidence needs a timezone-aware timestamp.')
    return value


def _clock(minute):
    return f'{minute // 60:02d}:{minute % 60:02d}'


def _minute(value):
    return value.hour * 60 + value.minute


def _rate(count, denominator):
    return {'count': count, 'denominator': denominator, 'rate': count / denominator if denominator else None}


@dataclass(frozen=True, order=True)
class Window:
    weekday: int
    start: int
    width: int

    @property
    def end(self):
        return self.start + self.width

    def contains(self, local, minutes):
        return local.weekday() == self.weekday and self.start <= _minute(local) and _minute(local) + minutes <= self.end

    def overlaps(self, other):
        return self.weekday == other.weekday and self.start < other.end and other.start < self.end


@dataclass(frozen=True)
class Week:
    identity: date
    raw: Mapping
    plan: object
    minutes: int

    @cached_property
    def opportunities(self):
        slots = [set() for _ in DAYS]
        step = timedelta(minutes=self.minutes)
        for part in self.plan.intervals:
            for i in range((part.end - part.start) // step):
                local = (part.start + i * step).astimezone(EASTERN)
                slots[local.weekday()].add(_minute(local))
        # A repeated clock hour must not silently lose an available candle.
        if sum(map(len, slots)) != self.raw['expected_bars']:
            raise ValueError('The supplied calendar does not reproduce this week’s native open slots.')
        return tuple(frozenset(slot) for slot in slots)

    def event(self, side, occurrence='first'):
        return _stamp(self.raw[side][occurrence]['start_utc']).astimezone(EASTERN)

    def contains(self, side, window, occurrence='first'):
        return window.contains(self.event(side, occurrence), self.minutes)

    def exposure(self, window, conditional=False):
        slots = self.opportunities[window.weekday]
        n = sum(window.start <= minute <= window.end - self.minutes for minute in slots)
        denom = len(slots) if conditional else self.raw['expected_bars']
        return n / denom if denom else 0., n * self.minutes == window.width


def _qualified(study, plans, *, include_shortened=False):
    series = study['series']
    if study.get('schema_version') != 1 or series.get('instrument') != 'XAGUSD' or series['minutes'] not in (1, 5, 15, 30, 60):
        raise ValueError('Expected a provider-separated XAGUSD weekly ledger at M1–H1.')
    minutes = series['minutes']
    now = _stamp(study['as_of_utc'])
    schedule = {plan.week_end: plan for plan in plans}
    elapsed = []
    qualified = []
    for raw in study['weeks']:
        ending = date.fromisoformat(raw['week_end'])
        close = _stamp(raw['close_at'])
        if close > now:
            if raw['status'] == 'complete':
                raise ValueError('A future week cannot be marked complete.')
            continue
        if elapsed and ending - elapsed[-1] != timedelta(days=7):
            raise ValueError('The elapsed ledger must be consecutive and chronological.')
        elapsed.append(ending)
        accepted = ('regular', 'shortened') if include_shortened else ('regular',)
        if raw['status'] != 'complete' or raw['calendar_class'] not in accepted:
            continue
        if (ending not in schedule or schedule[ending].status != raw['calendar_class'] or not raw['expected_bars']
            or raw['observed_expected_bars'] != raw['expected_bars']
            or any(raw[k] != 0 for k in ('missing_bars', 'invalid_bars', 'off_grid_bars', 'conflicting_starts'))):
            raise ValueError('Qualified input is not supported by a clean full-week ledger.')
        week = Week(ending, raw, schedule[ending], minutes)
        if close != (week.plan.scheduled_close or week.plan.intervals[-1].end):
            raise ValueError('Weekly evidence and the authoritative close disagree.')
        for side in ('high', 'low'):
            first, last = (week.event(side, when) for when in ('first', 'last'))
            if (first.astimezone(timezone.utc) > last.astimezone(timezone.utc)
                or any(_minute(event) not in week.opportunities[event.weekday()] for event in (first, last))
                or any(not any(part.start <= event.astimezone(timezone.utc)
                               and event.astimezone(timezone.utc) + timedelta(minutes=minutes) <= part.end
                               for part in week.plan.intervals) for event in (first, last))
                or any(week.raw[side][when]['eastern_weekday'] != DAYS[event.weekday()]
                       for when, event in zip(('first', 'last'), (first, last)))):
                raise ValueError('An extreme does not match its scheduled native candle or Eastern calendar label.')
        qualified.append(week)
    return series, now, elapsed, qualified


def _pool(weeks, minutes):
    native = [set() for _ in DAYS]
    for week in weeks:
        for accum, slots in zip(native, week.opportunities):
            accum.update(slots)
    widths = [*([15] if minutes <= 15 else []), *([30] if minutes <= 30 else []), 60, 120, 180, 240]
    for day, slots in enumerate(native):
        if not slots:
            continue
        for width in widths:
            starts = (range(0, 1440, min(width, 60)) if minutes < 60 else sorted(slots))
            for start in starts:
                if start + width <= 1440 and all(minute in slots for minute in range(start, start + width, minutes)):
                    yield Window(day, start, width)


def _top(candidates, counts, day=None):
    subset = [w for w in candidates if day is None or w.weekday == day]
    return sorted(subset, key=lambda w: (-counts[w], w))


def _evidence(window, weeks, side, occurrence='first'):
    on_day = [w for w in weeks if w.event(side, occurrence).weekday() == window.weekday]
    opportunity = [w.exposure(window) for w in weeks]
    baseline = sum(rate for rate, _ in opportunity) / len(weeks)
    day_baseline = sum(w.exposure(window, True)[0] for w in on_day) / len(on_day) if on_day else None
    count = sum(w.contains(side, window, occurrence) for w in on_day)
    return {'weekday': DAYS[window.weekday], 'start_et': _clock(window.start), 'end_et': _clock(window.end),
            'minutes': window.width, 'joint': _rate(count, len(weeks)), 'conditional': _rate(count, len(on_day)),
            'uniform_open_time_joint_baseline': baseline, 'uniform_open_time_conditional_baseline': day_baseline,
            'fully_open_weeks': sum(full for _, full in opportunity)}


def _describe(weeks, side, occurrence='first', *, detail=False):
    n = len(weeks)
    weekday = Counter(w.event(side, occurrence).weekday() for w in weeks)
    day_max = max(weekday.values(), default=0)
    distribution = {day: _rate(weekday[i], n) for i, day in enumerate(DAYS)}
    dominant = [d for d, frequency in weekday.items() if frequency == day_max]
    if not n:
        return {'n': n, 'weekdays': distribution, 'primary_weekdays': [], 'primary_timing': {},
                'global_hour': [], 'secondary_hours': []}
    minutes = weeks[0].minutes
    pool = tuple(_pool(weeks, minutes))
    hits = Counter()
    for w in weeks:
        local = w.event(side, occurrence)
        for window in pool:
            if window.contains(local, minutes):
                hits[window] += 1
    by_width = {width: tuple(win for win in pool if win.width == width and hits[win])
                for width in sorted({win.width for win in pool})}

    def modes(eligible):
        ordered = _top(eligible, hits)
        return [_evidence(win, weeks, side, occurrence) for win in ordered if hits[win] == hits[ordered[0]]]

    out = {'n': n, 'weekdays': distribution, 'primary_weekdays': [DAYS[d] for d in sorted(dominant)],
           'primary_timing': {DAYS[d]: modes(w for w in by_width.get(60, ()) if w.weekday == d) for d in sorted(dominant)},
           'global_hour': modes(by_width.get(60, ())) }
    if not detail:
        return out
    out['windows_by_day'] = {label: {str(width): modes(w for w in options if w.weekday == day)
                                     for width, options in by_width.items()}
                             for day, label in enumerate(DAYS)}
    out['native_joint_distributions'] = {str(width): [_evidence(win, weeks, side, occurrence)
                                                      for win in _top(options, hits)]
                                          for width, options in by_width.items() if width <= 60}
    # Meaningful secondary is a descriptive screen, not a claim of predictive significance.
    ranked = _top(by_width.get(60, ()), hits)
    primary = {win for win in ranked if win.weekday in dominant and hits[win] == max(
        hits[c] for c in ranked if c.weekday == win.weekday)}
    out['secondary_hours'] = [evidence for win in ranked if win not in primary and hits[win] >= 4
                              and (evidence := _evidence(win, weeks, side, occurrence))['joint']['rate']
                              > evidence['uniform_open_time_joint_baseline']][:3]
    # Compare durations separately; same-width nonoverlapping windows cannot double-count a week.
    out['best_disjoint_pairs'] = {}
    for width in (60, 120, 180, 240):
        candidates = _top(by_width.get(width, ()), hits)
        pairs = [(hits[a] + hits[b], a, b) for i, a in enumerate(candidates) for b in candidates[i + 1:] if not a.overlaps(b)]
        if not pairs:
            continue
        count, a, b = sorted(pairs, key=lambda p: (-p[0], p[1], p[2]))[0]
        first, second = (_evidence(win, weeks, side, occurrence) for win in (a, b))
        out['best_disjoint_pairs'][str(width)] = {'joint': _rate(count, n), 'windows': [first, second],
            'uniform_open_time_baseline': first['uniform_open_time_joint_baseline'] + second['uniform_open_time_joint_baseline']}
    days_by_session = Counter((DAYS[w.event(side, occurrence).weekday()], w.raw[side][occurrence]['reference_session']) for w in weeks)
    out['regional_sessions'] = [{'weekday': day, 'session': session, 'joint': _rate(count, n),
        'conditional': _rate(count, weekday[DAYS.index(day)])} for (day, session), count in days_by_session.most_common()]
    return out


def _right_tail(observed, probabilities):
    # Exact Poisson-binomial survival with varying, predeclared opportunity per week.
    dist = [1.0] + [0.0] * len(probabilities)
    for i, p in enumerate(probabilities):
        for k in range(i + 1, 0, -1):
            dist[k] = dist[k] * (1 - p) + dist[k - 1] * p
        dist[0] *= 1 - p
    return min(1.0, sum(dist[observed:]))


def _validation(weeks):
    split = len(weeks) * 3 // 5
    train, heldout = weeks[:split], weeks[split:]
    if len(train) < MIN_SCREEN_WEEKS or len(heldout) < 20:
        return {'status': 'insufficient_chronological_sample', 'train_n': len(train), 'holdout_n': len(heldout), 'tests': []}
    pool = [win for win in _pool(train, train[0].minutes) if win.width in (60, 120, 180, 240)]
    results = []
    for side in ('high', 'low'):
        weekday = Counter(w.event(side).weekday() for w in train)
        dominant = sorted(weekday, key=lambda d: (-weekday[d], d))[0]
        count = Counter({win: sum(w.contains(side, win) for w in train) for win in pool})
        for role, width in (('weekday_hour', 60), ('weekday_2h', 120), ('weekday_3h', 180), ('weekday_4h', 240), ('global_hour', 60)):
            conditional = role != 'global_hour'
            picks = _top((w for w in pool if w.width == width), count, dominant if conditional else None)
            if not picks:
                continue
            win = picks[0]
            sample = [w for w in heldout if w.event(side).weekday() == win.weekday] if conditional else heldout
            probabilities = [w.exposure(win, conditional)[0] for w in sample]
            observed = sum(w.contains(side, win) for w in sample)
            p = _right_tail(observed, probabilities) if sample else None
            results.append({'role': role, 'side': side, 'selected_from_training': _evidence(win, train, side),
                            'holdout': _rate(observed, len(sample)), 'expected_holdout_count': sum(probabilities),
                            'p_nominal': p})
    for row in results:
        # Fixed ten tests: two sides x four conditional widths + one joint hourly window.
        row['p_bonferroni'] = min(1., row['p_nominal'] * 10) if row['p_nominal'] is not None else None
        row['passes_screen'] = bool(row['holdout']['denominator'] >= 20
                                   and row['p_bonferroni'] is not None and row['p_bonferroni'] <= .05)
    return {'status': 'chronological_uniform_baseline_screen_only', 'train_n': len(train), 'holdout_n': len(heldout),
            'training_through': train[-1].identity.isoformat(), 'heldout_from': heldout[0].identity.isoformat(),
            'uniform_baseline_caveat': 'Session duration is not volatility or a predictive benchmark.', 'tests': results}


def _forensics(weeks, side):
    opening_hour = Window(6, 18 * 60, 60)
    first_hits = [w for w in weeks if w.contains(side, opening_hour)]
    same_day_last = sum(w.contains(side, opening_hour, 'last') for w in weeks)
    previous = {w.identity: w for w in weeks}
    gaps = [(w, w.raw['weekly_open'] - previous[w.identity - 7 * _DAY].raw['weekly_close'])
            for w in first_hits if w.identity - 7 * _DAY in previous]
    return {'reopen_first': _rate(len(first_hits), len(weeks)), 'reopen_last': _rate(same_day_last, len(weeks)),
            'reopen_first_native_candle': sum(w.event(side).astimezone(timezone.utc) == _stamp(w.raw['open_at']) for w in first_hits),
            'reopen_mapped_to_monday_trading_date': sum(w.raw[side]['first']['trading_weekday'] == 'Monday' for w in first_hits),
            'daylight_time_reopen_hits': sum(bool(w.event(side).dst()) for w in first_hits),
            'standard_time_reopen_hits': sum(not w.event(side).dst() for w in first_hits),
            'direction_consistent_opening_gap': _rate(sum(gap > 0 if side == 'high' else gap < 0 for _, gap in gaps), len(gaps)),
            'extreme_repeats': _rate(sum(w.raw[side]['occurrence_count'] > 1 for w in weeks), len(weeks)),
            'trading_weekday_distribution': dict(Counter(w.raw[side]['first']['trading_weekday'] for w in weeks))}


def _regimes(weeks):
    median_window = 26
    past = []
    groups = {'retrospective_outcome': {}, 'retrospective_range': {}, 'previous_observed_regime': {}}
    prior_week = None
    for w in weeks:
        raw = w.raw
        magnitude = raw['weekly_range']
        efficiency = (raw['weekly_close'] - raw['weekly_open']) / magnitude if magnitude else 0.
        regime = 'bullish' if efficiency >= .50 else 'bearish' if efficiency <= -.50 else 'consolidating' if abs(efficiency) <= .25 else 'mixed'
        groups['retrospective_outcome'].setdefault(regime, []).append(w)
        if len(past) >= 13:
            baseline = median(past[-median_window:])
            label = 'higher_range' if magnitude > baseline else 'lower_or_equal_range'
            groups['retrospective_range'].setdefault(label, []).append(w)
        if prior_week and w.identity - prior_week[0] == 7 * _DAY:
            key = prior_week[1]
            groups['previous_observed_regime'].setdefault(key, []).append(w)
            if key != regime:
                groups['retrospective_outcome'].setdefault('transition_from_previous', []).append(w)
        prior_week = w.identity, regime
        past.append(magnitude)
    return {kind: {label: {'n': len(rows), 'high': _describe(rows, 'high'), 'low': _describe(rows, 'low')}
                   for label, rows in entries.items()} for kind, entries in groups.items()}


def _recent(elapsed, weeks, detailed_horizons=()):
    result = {}
    for size in HORIZONS:
        dates = set(elapsed[-size:])
        rows = [w for w in weeks if w.identity in dates]
        baseline = [w for w in weeks if dates and w.identity < min(dates)]
        samples = {side: _describe(rows, side, detail=size in detailed_horizons) for side in ('high', 'low')}
        change = {}
        for side, sample in samples.items():
            hist = _describe(baseline, side)
            if not hist['n'] or not sample['n']:
                change[side] = {'status': 'not_comparable', 'disjoint_prior_n': hist['n']}
                continue
            change[side] = {'status': 'descriptive_only' if len(rows) >= MIN_SCREEN_WEEKS else 'small_recent_sample',
                            'disjoint_prior_n': hist['n'], 'disjoint_prior_primary_weekdays': hist['primary_weekdays'],
                            'disjoint_prior_primary_timing': hist['primary_timing'],
                            'weekday_rate_change': {day: sample['weekdays'][day]['rate'] - hist['weekdays'][day]['rate'] for day in DAYS}}
        result[str(size)] = {'elapsed_in_ledger': len(dates), 'n': len(rows), 'sample': samples, 'disjoint_comparison': change}
    return result


def _next_windows(primary, prospective_plans, now):
    picks = {}
    for side, stats in primary.items():
        primary_intervals = [p for intervals in stats['primary_timing'].values() for p in intervals]
        for role, intervals in (('primary_weekday', primary_intervals), ('independent_joint_hour', stats['global_hour'])):
            for picked in intervals:
                for plan in prospective_plans:
                    if plan.status != 'regular':
                        continue
                    monday = plan.week_end - timedelta(days=4)
                    d = DAYS.index(picked['weekday'])
                    day_date = monday + timedelta(days=d if d < 6 else -1)
                    start = datetime.combine(day_date, time.fromisoformat(picked['start_et']), EASTERN)
                    end = start + timedelta(minutes=picked['minutes'])
                    if start > now and any(i.start <= start.astimezone(timezone.utc) and end.astimezone(timezone.utc) <= i.end for i in plan.intervals):
                        key = (start.isoformat(), side, end.isoformat())
                        row = picks.setdefault(key, {'side': side, 'start_et': key[0], 'end_et': key[2],
                                                      'status': 'historical_reference_only', 'archive_joint': picked['joint'],
                                                      'roles': []})
                        row['roles'].append(role)
                        break
    return [picks[key] for key in sorted(picks)]


def analyze_silver(study: Mapping, plans: Sequence, upcoming_plans: Sequence = (), upcoming_events: Sequence = (),
                   *, include_shortened=False, detailed_horizons=()) -> dict:
    """Produce one provider's V6-ready packet. No trade, notice, or score hooks."""
    series, now, elapsed, weeks = _qualified(study, plans, include_shortened=include_shortened)
    primary = {side: _describe(weeks, side, detail=True) for side in ('high', 'low')}
    recent = _recent(elapsed, weeks, detailed_horizons)
    events = [e for e in upcoming_events if _stamp(e['scheduled_at']) > now and e.get('source_url', '').startswith('https://')]
    historical_events = sum(bool(w.raw.get('events')) for w in weeks)
    return {'schema': 'harmonexus.wei.silver.v2', 'instrument': 'XAGUSD', 'timezone': 'America/New_York',
            'as_of_utc': now.isoformat(), 'series': dict(series),
            'coverage': {'n': len(weeks), 'elapsed_weeks': len(elapsed),
                         'first_week_end': weeks[0].identity.isoformat() if weeks else None,
                         'last_week_end': weeks[-1].identity.isoformat() if weeks else None,
                         'current_52_week_n': recent['52']['n'], 'end_of_horizon': elapsed[-1].isoformat() if elapsed else None},
            'long_term': primary, 'last_occurrence_sensitivity': {side: _describe(weeks, side, 'last') for side in primary},
            'sunday_reopen_audit': {side: _forensics(weeks, side) for side in primary},
            'recent': recent, 'chronological_validation': _validation(weeks),
            'regime_research': _regimes(weeks),
            'historical_events': {'annotated_week_count': historical_events,
                                  'status': 'event_effect_not_qualified'},
            'upcoming_events': sorted(events, key=lambda e: _stamp(e['scheduled_at'])),
            'next_historical_reference_windows': _next_windows(primary, upcoming_plans, now),
            'next_operational_window': None,
            'qualification': {'descriptive': 'available' if weeks else 'insufficient',
                              'prediction': 'not_qualified', 'operational_notification': 'disabled'},
            'supporting_research': ['docs/WEI_001_CHAR01_FOUNDATION.md', 'docs/WEI_002_SILVER_REPORT.md']}


def operator_view(packet: Mapping) -> dict:
    """Narrow integration handoff; no weekly price ledger, raw inputs, or storage paths."""
    if packet.get('schema') != 'harmonexus.wei.silver.v2' or packet.get('instrument') != 'XAGUSD':
        raise ValueError('Unsupported weekly-intelligence publication.')
    archival = packet['long_term']
    recent = packet['recent']
    return {'schema': 'harmonexus.wei.silver.operator.v1', 'instrument': 'XAGUSD', 'timezone': 'America/New_York',
            'as_of_utc': packet['as_of_utc'], 'coverage': packet['coverage'], 'qualification': packet['qualification'],
            'evidence_state': 'historical_descriptive_only',
            'high': {key: archival['high'][key] for key in ('primary_weekdays', 'weekdays', 'primary_timing', 'secondary_hours', 'global_hour')},
            'low': {key: archival['low'][key] for key in ('primary_weekdays', 'weekdays', 'primary_timing', 'secondary_hours', 'global_hour')},
            'recent_week_counts': {horizon: data['n'] for horizon, data in recent.items()},
            'historical_reference_windows': packet['next_historical_reference_windows'],
            'upcoming_events': packet['upcoming_events'], 'next_operational_window': None}
