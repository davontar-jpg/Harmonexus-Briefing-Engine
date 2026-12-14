"""Read-only V6 instrument timing, global directory, and chronological watch view."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

import plotly.graph_objects as go
import streamlit as st

from .terminal_visual import TOKENS, plotly_terminal_layout
from .wei_publication import (
    PERIODS, SIDES, WEEKDAYS, catalyst_context, label_clock, primary_days, primary_timing, selected_period,
    reviewed_watches, share, timestamp, weekly_extreme, window_text,
)


_BUCKETS = {'day': 'Weekday distribution', '60': 'Hourly joint map', '30': '30-minute joint map', '15': '15-minute joint map'}
_SORT = ('Upcoming watch', 'Weekday', 'Instrument', 'Asset class', 'Weekly high', 'Weekly low')
_ASSETS = {'metal': 'Metals', 'equity': 'Equity indices', 'fx-index': 'Dollar index', 'fx': 'Currencies',
           'fx-cross': 'Currency crosses', 'rate': 'Treasury rates', 'energy': 'Energy'}


def _e(value):
    return escape(str(value), quote=True)


def _now():
    return datetime.now(timezone.utc)


def _state_label(record, period):
    if record.get('context_only'):
        return 'Separate quote series · not the underlying benchmark or fixing'
    return f"Historical · {period['n']}/{period['elapsed']} eligible weeks" if period['n'] != period['elapsed'] else 'Historical · not a forecast'


def _occurrence_summary(stats, period):
    primary = primary_days(stats)
    picks = primary_timing(stats)
    day_frequency = share(max(stats['days']), period['n'])
    if len(primary) > 1:
        day_frequency += ' per tied day'
    frequency = share(picks[0]['count'], period['n']) if picks else 'Unavailable'
    if len(picks) > 1 and len({p['count'] for p in picks}) == 1:
        frequency += ' per tied hour'
    elif len(picks) > 1:
        frequency = 'Varies by day; inspect below'
    shown = window_text(picks[:3], include_day=len(primary) > 1)
    if len(picks) > 3:
        shown += f' + {len(picks) - 3} tied'
    return ' / '.join(primary), shown, day_frequency, frequency


def executive_markup(symbol, record, period):
    cards = []
    for side in SIDES:
        day, clock, day_frequency, window_frequency = _occurrence_summary(period['extremes'][side], period)
        cards.append(f'<article class="hbe-wei-card hbe-wei-{side}">'
            f'<h3>Weekly {side}</h3><strong>{_e(day)}</strong><p class="hbe-wei-clock">{_e(clock)} ET</p>'
            f'<dl><div><dt>Weekday occurrence</dt><dd>{_e(day_frequency)}</dd></div>'
            f'<div><dt>Day + time occurrence</dt><dd>{_e(window_frequency)}</dd></div></dl></article>')
    first = period['first_week']
    last = period['last_week']
    return (f'<section class="hbe-wei-unit" aria-label="Weekly Extreme Intelligence for {_e(symbol)}">'
            '<header class="hbe-wei-heading"><div><span class="hbe-eyebrow">Temporal intelligence · Eastern Time</span>'
            '<h2>Weekly Extreme Intelligence</h2></div>'
            f'<span class="hbe-wei-state">{_e(_state_label(record, period))}</span></header>'
            f'<div class="hbe-wei-grid">{"".join(cards)}</div>'
            f'<p class="hbe-wei-credit">{_e(PERIODS[record["default"]])} · {_e(first)} → {_e(last)} · '
            f'{_e(period["source"])} · {_e(period["market"])}</p></section>')


_EMPTY_MARKUP = ('<section class="hbe-wei-unit hbe-wei-empty" aria-label="Weekly Extreme Intelligence">'
                 '<span class="hbe-eyebrow">Temporal intelligence · coverage gate</span>'
                 '<h2>Weekly Extreme Intelligence</h2><p>No verified intraday timing cohort is published for this instrument. '
                 'A missing observation is not a zero, and daily or monthly levels cannot identify an hourly extreme.</p></section>')


def _eastern_window(row, *, dated=True):
    day = row.start.strftime('%a %b %d') if dated else row.start.strftime('%A')
    close = '24:00' if row.end.date() != row.start.date() else row.end.strftime('%H:%M')
    return f'{day} · {row.start:%H:%M}–{close} ET'


def _event_text(event):
    name, stamp, _ = event
    return f'{stamp:%a %b %d} · {stamp:%H:%M} ET · {name}'


def watch_catalyst(row, now):
    """Match the default reminder's release horizon, not the viewer's calendar day."""
    week_end = row.start.date() + timedelta(days=(4-row.start.weekday())%7)
    target = row.start.astimezone(timezone.utc) - timedelta(minutes=60)
    cutoff = max(target, timestamp(now) or target)
    return next((event for event in catalyst_context(row.symbol, cutoff)
                 if row.start.date() <= event[1].date() <= week_end), None)


def _recent_pattern(record):
    latest = record['periods'].get('13')
    middle = record['periods'].get('26')
    annual = record['periods'].get('52')
    if not latest or not middle or not annual:
        return 'A recent-versus-annual comparison is not supported by the verified periods.'
    fragments = []
    for side in SIDES:
        keys = [primary_days(period['extremes'][side]) for period in (latest, middle, annual)]
        if keys[0] == keys[1] and keys[0] != keys[2]:
            fragments.append(f'{" / ".join(keys[0])} led {side}s in both the 13- and 26-week samples, versus {" / ".join(keys[2])} over 52.')
        elif keys[0] == keys[1] == keys[2]:
            fragments.append(f'{" / ".join(keys[0])} led {side}s in all three samples.')
        else:
            fragments.append(f'The leading {side} weekday varies across periods.')
    ordinary = record.get('regular_high_days')
    if ordinary and tuple(ordinary) != primary_days(annual['extremes']['high']):
        fragments.append(f"Excluding shortened weeks, {' / '.join(ordinary)} led highs.")
    return ' '.join(fragments) + ' Observed frequencies, not a projected extreme.'


def _briefing_cards(symbol, record, period, at, event_rows):
    samples = []
    for side in SIDES:
        stats = period['extremes'][side]
        if stats['joint']:
            joint = stats['joint'][0]
            samples.append(f"{side.title()}: {window_text([joint], include_day=True)} ET · {share(joint['count'], period['n'])}")
        if stats['secondary']:
            alternative = stats['secondary'][0]
            samples.append(f"{side.title()} span: {window_text([alternative], include_day=True)} ET · {share(alternative['count'], period['n'])}")
    next_rows = reviewed_watches(symbol, at)
    if next_rows:
        earliest = next_rows[0]
        sides = ' / '.join(w.side.title() for w in next_rows if w.start == earliest.start and w.end == earliest.end)
        watch = f'{sides} · {_eastern_window(earliest)} · {earliest.status}. Telegram target: {earliest.delivery}; delivery not verified here.'
    else:
        watch = 'Unavailable · A current provider-reviewed schedule is required.'
    event_markup = []
    for event in event_rows[:2]:
        body = _e(_event_text(event))
        event_markup.append(f'<a href="{_e(event[2])}">{body}</a>' if event[2] else body)
    entries = [
        ('Secondary windows', '<br>'.join(_e(value) for value in samples) or 'No supported secondary concentration.'),
        ('Next extreme watch', _e(watch)),
        ('Catalyst watch', '<br>'.join(event_markup) or 'No verified upcoming release in the published horizon.'),
        ('Recent pattern', _e(_recent_pattern(record))),
    ]
    st.html('<div class="hbe-wei-context">' + ''.join(f'<section><h3>{heading}</h3><p>{body}</p></section>' for heading, body in entries) + '</div>')


def make_timing_chart(period, side, mode):
    """Pure historical figure: absent cells are gaps and qualified zeroes remain zero."""
    sample = period['extremes'][side]
    n = period['n']
    layout = plotly_terminal_layout()
    layout['margin'] = {'l': 8, 'r': 8, 't': 10, 'b': 28}
    color = TOKENS['identity'] if side == 'high' else TOKENS['bullish']
    if mode == 'day':
        chart = go.Figure(go.Bar(x=[count/n for count in sample['days']], y=list(WEEKDAYS), orientation='h',
                                   marker_color=color, customdata=sample['days'],
                                   hovertemplate=f'%{{y}}<br>%{{customdata}}/{n} weeks (%{{x:.1%}})<extra></extra>'))
        layout['height'] = 289
        layout['xaxis'] |= {'tickformat': '.0%', 'rangemode': 'tozero', 'title': 'Share of eligible weeks'}
    else:
        width = int(mode)
        exposed = {(d, m): (count, obs) for d, m, count, obs in sample['maps'][mode]}
        starts = list(range(0, 1440, width))
        values, tooltips = [], []
        for day in range(7):
            values.append([])
            tooltips.append([])
            for start in starts:
                cell = exposed.get((day, start))
                values[-1].append(None if cell is None else cell[0] / n)
                detail = (f'{cell[1]} open weeks' if cell[1] else 'Per-cell exposure unavailable') if cell else ''
                tooltips[-1].append(f'{WEEKDAYS[day]} {label_clock(start)}–{label_clock(start + width)} ET<br>'
                                    f'{share(cell[0], n)} · {detail}' if cell else '')
        chart = go.Figure(go.Heatmap(x=[label_clock(x) for x in starts], y=list(WEEKDAYS), z=values,
                                    text=tooltips, hovertemplate='%{text}<extra></extra>', hoverongaps=False,
                                    zmin=0, colorscale=[[0, TOKENS['raised']], [.19, TOKENS['strong-rule']], [1, color]],
                                    colorbar={'tickformat': '.0%', 'thickness': 8, 'len': .83, 'xpad': 5,
                                              'tickfont': {'size': 9}}, xgap=1, ygap=2))
        layout['height'] = 300
        layout['xaxis'] |= {'tickmode': 'array', 'tickvals': [label_clock(x) for x in (0, 360, 720, 1080)],
                            'title': 'Eastern candle-open time'}
    layout['yaxis']['autorange'] = 'reversed'
    chart.update_layout(**layout, dragmode=False)
    return chart


def _timing_map(symbol, record):
    st.html('<header class="hbe-wei-section"><h3>Historical timing map</h3>'
            '<p>Explore joint day-and-time occurrences or inspect an exact cell.</p></header>')
    first, second, third = st.columns((1.35, 1, 1.3))
    with first:
        options = tuple(record['periods'])
        period_key = st.selectbox('Historical period', options, index=options.index(record['default']), format_func=PERIODS.__getitem__,
                                  key=f'wei_period_{symbol}')
    period = record['periods'][period_key]
    with second:
        side = st.selectbox('Weekly extreme', SIDES, format_func=lambda key: f'Weekly {key}', key=f'wei_side_{symbol}')
    with third:
        modes = tuple(k for k in _BUCKETS if k == 'day' or k in period['extremes'][side]['maps'])
        mode = st.selectbox('Timing resolution', modes, index=modes.index('60'), format_func=_BUCKETS.__getitem__,
                            key=f'wei_view_{symbol}_{period_key}_{side}')
    st.caption(f"{period['source']} · {period['n']} eligible of {period['elapsed']} elapsed weeks. "
               'Hourly bars never imply a 15-minute observation.')
    st.plotly_chart(make_timing_chart(period, side, mode), width='stretch', theme=None,
                    config={'displayModeBar': False, 'scrollZoom': False}, key=f'wei_plot_{symbol}_{period_key}_{side}_{mode}')
    st.html('<p class="hbe-wei-legend"><span>Dark tile: observed zero</span><span>Blank: unavailable / no verified exposure</span>'
            '<span>Forecast status: not qualified</span></p>')
    stats = period['extremes'][side]
    if mode != 'day':
        weekday, bucket = st.columns(2)
        with weekday:
            day_index = st.selectbox('Inspect weekday', range(7), format_func=WEEKDAYS.__getitem__, key=f'wei_inspect_day_{symbol}')
        with bucket:
            width = int(mode)
            stamp = st.selectbox('Inspect time ET', range(0, 1440, width),
                                 format_func=lambda start: f'{label_clock(start)}–{label_clock(start + width)}',
                                 key=f'wei_inspect_hour_{symbol}_{mode}')
        cell = next((cell for cell in stats['maps'][mode] if cell[:2] == [day_index, stamp]), None)
        note = 'Unavailable: the selected cell has no verified observation/exposure.' if not cell else (
            f"{WEEKDAYS[day_index]} · {'Observed zero' if not cell[2] else 'Historical occurrences'}: {share(cell[2], period['n'])} overall · "
            f"{share(cell[2], stats['days'][day_index])} within weekday")
        st.html(f'<p class="hbe-wei-inspector" role="status">{_e(note)}</p>')


def _supporting(record, period, symbol):
    with st.expander('Supporting Research & Validation', expanded=False, key=f'wei_evidence_{symbol}', on_change='rerun') as part:
        if not part.open:
            return
        evidence = record['evidence']
        items = [(f'{PERIODS[key]} · {row["source"]}', f'{row["n"]}/{row["elapsed"]} weeks · {row["minutes"]}-minute source')
                 for key, row in record['periods'].items()]
        items.append(('Native ledger reconciliation', f"{evidence['verified_weeks']} verified weeks · {evidence['native_h1']} H1 / {evidence['native_d1']} D1 / {evidence['native_w1']} W1"))
        items.append(('Schedule sensitivity', f"{evidence['ordinary']} ordinary / {evidence['shortened']} shortened weeks"))
        for title, n_key, h_key, l_key in [('OANDA chart check', 'chart_weeks', 'chart_high_match', 'chart_low_match'),
                                          ('Forexite corroboration', 'forexite_weeks', 'forexite_high_match', 'forexite_low_match'),
                                          ('HistData corroboration', 'histdata_weeks', 'histdata_high_match', 'histdata_low_match')]:
            if n := evidence.get(n_key):
                items.append((title, f'{evidence[h_key]}/{n} high hours and {evidence[l_key]}/{n} low hours matched exactly (sample only)'))
        for title, key in [('Chronological evaluation', 'chronology'), ('Long-term evaluation', 'long_term_chronology')]:
            proof = evidence.get(key)
            if proof:
                items.append((title, f"{proof['training_weeks']} training / {proof['holdout_weeks']} holdout weeks · {proof['tests_passing_screen']} passed baseline screens · Predictive: {proof['predictive']}"))
        st.html('<dl class="hbe-wei-evidence">' + ''.join(f'<div><dt>{_e(title)}</dt><dd>{_e(value)}</dd></div>' for title, value in items) + '</dl>')
        st.caption('Weekday frequency divides by eligible weeks. Conditional timing divides by occurrences on the specific weekday. Joint frequency divides by all eligible weeks. Different providers remain separate.')
        st.caption('No historical window declares the current weekly extreme final. All publication and delivery safeguards remain read-only.')
        st.markdown('[FXOpen source and data API](https://api-hub.fxopen.com/swagger/index.html)')


def render_weekly_instrument(symbol, catalysts=(), *, now=None):
    at = _now() if now is None else now
    record = weekly_extreme(symbol, as_of=at)
    with st.container(key=f'hbe_wei_workspace_{symbol}'):
        if not record:
            st.html(_EMPTY_MARKUP)
            return
        period = selected_period(record)
        st.html(executive_markup(symbol, record, period))
        _briefing_cards(symbol, record, period, at, catalyst_context(symbol, at, catalysts))
        _timing_map(symbol, record)
        _supporting(record, period, symbol)


def directory_rows(registry, at, sort_by):
    rows = []
    for symbol, instrument in registry.items():
        record = weekly_extreme(symbol, as_of=at)
        period = selected_period(record) if record else None
        soon = next(iter(reviewed_watches(symbol, at)), None)
        event = watch_catalyst(soon, at) if soon else next(iter(catalyst_context(symbol, at)), None)
        category = getattr(instrument, 'asset_class', None)
        asset = _ASSETS.get(category, category) if category else instrument.group
        summary = {side: _occurrence_summary(period['extremes'][side], period) if period else
                   ('Unavailable', '—', '—', '—') for side in SIDES}
        rows.append({'symbol': symbol, 'name': instrument.name, 'asset': asset, 'summary': summary,
                     'record': record, 'period': period, 'watch': soon, 'event': event})

    def sort(row):
        hi = row['summary']['high'][0].split(' / ')[0]
        lo = row['summary']['low'][0].split(' / ')[0]
        indices = [WEEKDAYS.index(d) if d in WEEKDAYS else 8 for d in (hi, lo)]
        return {'Upcoming watch': row['watch'].start.timestamp() if row['watch'] else float('inf'),
                'Weekday': tuple(indices), 'Instrument': row['symbol'], 'Asset class': row['asset'],
                'Weekly high': (indices[0], row['summary']['high'][1]),
                'Weekly low': (indices[1], row['summary']['low'][1])}[sort_by]

    return sorted(rows, key=lambda row: (row['symbol'] != 'XAGUSD', sort(row), row['symbol']))


def _table(title, headers, rows):
    head = ''.join(f'<th scope="col" role="columnheader">{_e(header)}</th>' for header in headers)
    body = ''.join('<tr role="row">' + ''.join(f'<td role="cell" data-label="{_e(header)}">{value}</td>'
                   for header, value in zip(headers, row)) + '</tr>' for row in rows)
    st.html(f'<section class="hbe-wei-table" tabindex="0" aria-label="{_e(title)}"><table role="table">'
            f'<thead role="rowgroup"><tr role="row">{head}</tr></thead><tbody role="rowgroup">{body}</tbody></table></section>')


def _link(symbol, label=None):
    query = urlencode({'view': 'instrument', 'instrument': symbol})
    return f'<a class="hbe-wei-link" href="?{_e(query)}" target="_self">{_e(label or symbol)}</a>'


def _directory(registry, at):
    sort, expand = st.columns((1.5, 1))
    with sort:
        order = st.selectbox('Sort instruments by', _SORT, key='wei_directory_order')
    with expand:
        expanded = st.checkbox('Show occurrence statistics', key='wei_directory_occurrence')
    items = directory_rows(registry, at, order)
    headers = ['Instrument', 'Weekly high day', 'High time ET', 'Weekly low day', 'Low time ET', 'Next extreme watch', 'Relevant catalyst']
    if expanded:
        headers += ['High day / day + time', 'Low day / day + time']
    values = []
    for row in items:
        name = _link(row['symbol']) + f'<small>{_e(row["name"])} · {_e(row["asset"])}</small>'
        if row['record'] and row['record'].get('context_only'):
            name += '<small>Separate quote context</small>'
        h, l = (row['summary'][side] for side in SIDES)
        watch = _eastern_window(row['watch']) if row['watch'] else 'Unavailable'
        event = _event_text(row['event']) if row['event'] else 'Unavailable'
        rest = [h[0], h[1], l[0], l[1], watch, event]
        if expanded:
            rest += [f'{h[2]} · {h[3]}', f'{l[2]} · {l[3]}']
        values.append([name, *map(_e, rest)])
    _table('Global weekly timing directory', headers, values)


def _watch_directory(registry, at):
    past = st.checkbox('Include recently passed windows', key='wei_show_passed')
    secondary = st.checkbox('Include optional secondary windows', key='wei_show_secondary')
    rows = sorted((row for symbol in registry for row in reviewed_watches(symbol, at, include_passed=past,
                                                                       include_secondary=secondary)),
                  key=lambda row: (row.start, row.symbol != 'XAGUSD', row.symbol, row.side))
    if not rows:
        st.html('<p class="hbe-wei-inspector" role="status">No upcoming timing reference is supported by current evidence.</p>')
    else:
        data = []
        for row in rows:
            event = watch_catalyst(row, at)
            data.append([_link(row.symbol), _e(f'{row.side.title()} · {row.role}'), _e(_eastern_window(row)),
                         _e(share(row.count, row.denominator)), _e(_event_text(event) if event else 'Unavailable'),
                         _e(row.status), _e(row.delivery)])
        _table('Chronological extreme windows', ('Instrument', 'Watch', 'Eastern Time', 'Historical occurrence',
               'Relevant catalyst', 'Window state', '60-minute reminder target'), data)
    st.caption('Provider-reviewed historical windows, not forecasts. The dashboard shows the default lead policy, not private Telegram preferences, scheduler state or delivery receipts.')


def render_weekly_directory(registry, *, now=None):
    at = _now() if now is None else now
    st.html('<section class="hbe-view-title hbe-wei-heading"><div><span class="hbe-eyebrow">Research directory · Eastern Time</span>'
            '<h2>Weekly Extreme Directory</h2><p>Historical cadence across the universe. Silver remains pinned; unsupported instruments are explicit.</p></div></section>')
    tabs = st.tabs(('Timing Directory', 'Upcoming Watch'), key='wei_directory_tab', on_change='rerun')
    if tabs[0].open:
        with tabs[0]:
            _directory(registry, at)
    if tabs[1].open:
        with tabs[1]:
            _watch_directory(registry, at)
