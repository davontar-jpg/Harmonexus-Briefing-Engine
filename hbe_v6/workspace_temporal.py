"""Historical frequency and timing context from the existing multi-instrument archive."""
from datetime import datetime
from functools import lru_cache
from html import escape
import json
from pathlib import Path

import streamlit as st

from security_redaction import redact_text

_DATA = Path(__file__).resolve().parents[1] / "data" / "research" / "harmonexus_research_library.normalized.json"
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _date(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else None
        return result if result and result.utcoffset() is not None else None
    except ValueError:
        return None


def _count(value):
    return value if type(value) is int and value > 0 else None


@lru_cache(maxsize=1)
def _archived_library():
    try:
        packet = json.loads(_DATA.read_text(encoding="utf-8"))
        rules = packet.get("hard_rules", {})
        if (packet.get("scope") != "multi_instrument_research_library"
                or rules.get("do_not_blend_instruments") is not True
                or rules.get("never_override_live_market_data") is not True):
            return None
        return packet
    except (OSError, ValueError):
        return None


def temporal_cohorts(item, packet=None):
    """Keep every registered provider cohort separate, with no future or cross-instrument readings."""
    packet = _archived_library() if packet is None else packet
    if not packet or not (published := _date(packet.get("generated_at"))) or published > item.generated_at:
        return ()
    ident = item.instrument["id"]
    aliases = {provider["symbol"] for provider in item.instrument.get("provider_symbols", ())
               if provider["provider"] == "research_library" and provider["access"] == "historical_only"}
    cohorts = []
    for alias in sorted(aliases):
        def rows(table):
            return [row for row in packet.get(table, ()) if row.get("engine_instrument") == ident
                    and row.get("research_symbol") == alias and row.get("supported", True) is True]

        meta = rows("instrument_map")
        if len(meta) != 1:
            continue
        entry = meta[0]
        first, last = _date(entry.get("start")), _date(entry.get("end"))
        if not first or not last or not first <= last <= published:
            continue
        seasonal_rows, hourly_rows, sessions = rows("seasonal_database"), rows("hourly_database"), rows("session_database")
        season = seasonal_rows[0] if len(seasonal_rows) == 1 else {}
        hour = hourly_rows[0] if len(hourly_rows) == 1 else {}
        conditions = []
        for field, label in (("best_month_name", "Strongest month in study"), ("worst_month_name", "Weakest month in study")):
            name = season.get(field)
            if name in _MONTHS:
                conditions.append((label, name))
        if season.get("best_dow") in _DAYS:
            conditions.append(("Strongest weekday in study", _WEEKDAYS[_DAYS.index(season["best_dow"])]))
        opt_hour = hour.get("most_volatile_hour_et")
        session = sessions[0].get("session_preference") if len(sessions) == 1 else None
        daily_only = entry.get("daily_only") is True or hour.get("daily_only") is True
        if not daily_only:
            if isinstance(session, str) and session in ("Asia", "London", "New York", "Overlap",
                                                         "Asian", "European", "US", "London/NY Overlap"):
                conditions.append(("Recorded session tendency", session))
            if type(opt_hour) is int and 0 <= opt_hour <= 23:
                conditions.append(("Hour with largest historical average range", f"{opt_hour:02d}:00 ET"))
        frequencies = []
        for row in rows("timing_windows"):
            day, kind, probability, n = row.get("day"), row.get("timing_type"), row.get("probability"), _count(row.get("sample_size"))
            if (row.get("machine_state") == "Any" and day in _WEEKDAYS and kind in ("high", "low") and n
                    and type(probability) in (int, float) and 0 <= probability <= 1):
                frequencies.append((f"Weekly {kind} formed on {day}", f"{probability:.1%}", n))
        cohorts.append({"alias": alias, "period": f"{first.date().isoformat()} to {last.date().isoformat()}",
                        "daily_only": daily_only, "conditions": tuple(conditions), "frequencies": tuple(frequencies)})
    return tuple(cohorts)


def render_shared_temporal(item):
    def safe(value):
        return escape(redact_text(str(value)), quote=True)

    st.html('<section class="hbe-panel"><h2>Instrument research cohorts</h2>'
            '<p class="hbe-context">Recorded historical tendencies are not calibrated forward probabilities. '
            'Provider cohorts and sampling windows are kept separate.</p></section>')
    cohorts = temporal_cohorts(item)
    if not cohorts:
        st.info("No registered research cohort is eligible as of this snapshot. A missing tendency is unknown, not zero.")
        return
    with st.expander("Seasonality, weekday and intraday details", expanded=False):
        for cohort in cohorts:
            summary = "".join(f'<li>{safe(name)}: <strong>{safe(value)}</strong></li>'
                              for name, value in cohort["conditions"])
            frequencies = "".join(f'<li>{safe(name)}: <strong>{safe(value)}</strong> · {n} weeks'
                                  f'{", limited sample" if n < 100 else ""}</li>'
                                  for name, value, n in cohort["frequencies"])
            restriction = ("Daily-only cohort: intraday and session findings are unavailable." if cohort["daily_only"]
                           else "No event-conditioned forward probability or remaining-range estimate was inferred.")
            st.html(f'<section class="hbe-panel"><h3>{safe(cohort["alias"])}</h3>'
                    f'<p class="hx-reading-note">{safe(cohort["period"])}</p>'
                    + (f'<ul>{summary}{frequencies}</ul>' if summary or frequencies else
                       '<p class="hbe-empty">No supported timing findings were published for this cohort.</p>')
                    + f'<p class="hx-reading-note">{safe(restriction)}</p></section>')
