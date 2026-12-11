"""Present approved market reference summaries outside the scored market desk."""
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode

import plotly.graph_objects as go
import streamlit as st

from .acquisition_catalog import PROVIDERS
from .terminal_views import _intro, _table, _text


def _symbol_link(symbol, row):
    query = escape(urlencode({"view": "instrument", "instrument": symbol}), quote=True)
    return f'<a href="?{query}" aria-label="Open {escape(symbol)} reference workspace">{escape(symbol)}</a> · {_text(row.instrument.name)}'


def render_reference_directory(references, *, ledger=False, priorities=()):
    if not references:
        st.caption("No qualified independent reference publication is attached.")
        return
    now = datetime.now(timezone.utc)
    title = "Acquisition ledger · public-source references" if ledger else "Published reference instruments · not ranked"
    _table(title, ("Instrument", "Publisher", "Product", "History", "Latest observation period",
                   "Operating status", "Recurring access cost"),
           ((_symbol_link(symbol, row), _text(PROVIDERS[row.instrument.provider].attribution),
             _text(f"{row.instrument.frequency.title()} · {row.instrument.basis}"),
             _text(f"{row.first_on} → {row.last_on} · {row.observations:,} observations"),
             _text(str(row.last_on)[:7] if row.instrument.frequency == "monthly" else row.last_on),
             _text(row.status(now) + (" · owner priority" if symbol in priorities else "")), "$0")
            for symbol, row in references.items()))
    st.caption("These instruments have validated reference coverage. They do not enter scoring, alerts, or rankings.")
    if ledger:
        for provider in dict.fromkeys(row.instrument.provider for row in references.values()):
            policy = PROVIDERS[provider]
            st.caption(f"[Source: {policy.attribution} · reuse terms]({policy.terms_url}). {policy.cadence} {policy.storage}")
        st.caption("Supported: dated levels, same-series historical change and reference range, monthly context. "
                   "Unavailable: tradable quotes, intraday structure, positioning, and scores. No raw archive is served.")


def _show_amount(value, *, signed=False):
    if value is None:
        return "Unavailable"
    number = format(value.normalize(), "f")
    return f"+{number}" if signed and value > 0 else number


def _monthly_axis(months):
    lookup = {key: (float(value), n) for key, value, n in months}
    first, last = [int(key[:4])*12+int(key[5:])-1 for key in (months[0][0], months[-1][0])]
    ids = [f"{ordinal//12:04d}-{ordinal%12+1:02d}" for ordinal in range(first, last+1)]
    return ids, [lookup.get(key, (None, None)) for key in ids]


def render_reference_workspace(row):
    spec = row.instrument
    policy = PROVIDERS[spec.provider]
    now = datetime.now(timezone.utc)
    status = row.status(now)
    monthly = spec.frequency == "monthly"
    formatted_day = str(row.last_on)[:7] if monthly else row.last_on.isoformat()
    unit = "bp" if spec.unit == "% yield" else spec.unit
    labels = ("1 month", "3 months", "12 months") if monthly else ("Previous observation", "5 observations", "21 observations")
    _intro("INDEPENDENT MARKET REFERENCE", spec.name, f"{spec.id} · {spec.basis}. {spec.analysis}")
    st.html('<div class="hbe-readings" aria-label="Reference qualification">'
            + "".join(f'<div class="hbe-reading"><span>{_text(label)}</span>'
                      f'<strong class="hbe-numeric">{_text(value)}</strong></div>'
                      for label, value in (
                          ("Operating status", status),
                          ("Latest dated level", f"{_show_amount(row.latest)} {spec.unit}"),
                          ("Observation period", formatted_day),
                          ("Private history coverage", f"{row.observations:,} observations"),
                      )) + "</div>")
    st.caption(f"[Source: {policy.attribution}]({spec.source_url}) · {spec.series} · "
               f"Retrieved {row.checked_at:%d %b %Y %H:%M UTC}. {policy.cadence}")
    if status.startswith("Research only"):
        st.warning("The observation is older than the expected publication window. The retained values are history, not current conditions.")
    if row.result != "verified":
        st.warning("The latest acquisition attempt did not verify this source. The previous dated publication is retained.")
    _table("Same-series historical change", ("Lookback", "Change", "Unit"),
           ((_text(label), _text(_show_amount(value, signed=True)), _text(unit))
            for label, value in zip(labels, row.changes)))
    st.caption(f"Observed reference-level span over the last {'12 published months' if monthly else '21 published observations'}: "
               f"{_show_amount(row.recent_range[0])}–{_show_amount(row.recent_range[1])} {spec.unit}. "
               "Not an intraday range or a forecast.")
    st.subheader("Monthly reference history")
    stamps, values = _monthly_axis(row.months)
    figure = go.Figure(go.Scatter(x=stamps, y=[level for level, _ in values],
                                  customdata=[n for _, n in values], mode="lines+markers", connectgaps=False,
                                  hovertemplate="%{x} · %{y:g}<br>%{customdata} observation(s)<extra></extra>"))
    figure.update_layout(template="plotly_dark", height=280, margin={"l": 18, "r": 18, "t": 14, "b": 25},
                         paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", yaxis_title=spec.unit,
                         xaxis={"type": "date", "nticks": 6})
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})
    st.caption("Original monthly survey values." if monthly else
               "Harmonexus mean of the publisher's dated daily references. The latest month may be incomplete; gaps are not filled.")
    with st.expander("Monthly values and coverage"):
        _table("Monthly reference values", ("Period", spec.unit, "Observations"),
               ((_text(key), _text(_show_amount(value)), _text(n)) for key, value, n in reversed(row.months)))
    st.info("No calibrated direction, confidence, auction structure, or live price signal is supported by this reference series.")
