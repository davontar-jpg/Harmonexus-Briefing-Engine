"""Read-only global view of the published model shared with Executive Briefing V2."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from math import isfinite
import re
from urllib.parse import urlencode

import streamlit as st

from security_redaction import redact_text
from .contracts import EvidenceStatus
from .terminal_navigation import owner_priorities
from .workspace_macro import _calendar, _daily_readings, _latest_relationship, _operational

_HEADINGS = {
    "CROSS-ASSET CONSENSUS", "CONSENSUS STRENGTH", "PRIMARY MARKET DRIVER", "CAPITAL ROTATION WATCH",
    "CONTRADICTIONS:", "PRIORITY INSTRUMENTS:",
}
_PRIORITY = re.compile(r"(\d+)\. ([A-Z0-9]+) - (Bullish|Bearish|Neutral) ([+−-]?\d+(?:\.\d+)?)/10(?:\s*[-·].*)?")
_UNAVAILABLE = "Unavailable from the qualified publication"


def _map(value):
    return value if isinstance(value, Mapping) else {}


def _stamp(value):
    try:
        value = datetime.fromisoformat(value) if isinstance(value, str) else value
        return value if isinstance(value, datetime) and value.utcoffset() is not None else None
    except ValueError:
        return None


def _safe(value, limit=220):
    if not isinstance(value, str):
        return ""
    return " ".join(redact_text(value).split())[:limit]


def _positive_pct(value):
    if re.fullmatch(r"\d{1,3}%", value or "") and int(value[:-1]) <= 100:
        return value
    return ""


def _blocks(source):
    if not isinstance(source, str) or len(source) > 100_000:
        return {}
    sections, waiting, active = {}, False, None
    for raw in source.splitlines():
        line = raw.strip()
        if line and set(line) == {"━"}:
            active, waiting = None, True
        elif waiting and line:
            waiting = False
            if line in _HEADINGS:
                if line in sections:
                    return {}  # Mixed/duplicated templates cannot establish identity.
                active = line
                sections[active] = []
        elif active and line and len(sections[active]) < 30:
            sections[active].append(_safe(line))
    return sections


def _fresh_model(item):
    fact = item.evidence["directional_score"]
    return fact.status is EvidenceStatus.MODELED and fact.published_at is not None


def _biased(item):
    return _map(item.evidence["directional_score"].value).get("signed_calibrated")


@dataclass(frozen=True)
class CommandPublication:
    published_at: datetime
    score_stamp: datetime
    regime: str
    agreement: str
    participation: str
    driver: str
    rotation: str
    consensus: tuple[str, ...]
    contradictions: tuple[str, ...]
    priorities: tuple[str, ...]
    cio: str


def _public_cio(runtime, generated, stamp):
    """Optional safe seam. Never read the frozen delivery property or a legacy CIO paragraph."""
    packet = _map(runtime.get("executive_v2_public"))
    if (packet.get("schema") == "harmonexus.executive-v2.operator.v1"
            and packet.get("formatter") == "Executive Briefing V2"
            and packet.get("runtime_id") == runtime.get("runtime_id")
            and _stamp(packet.get("published_at")) == generated
            and _stamp(packet.get("score_published_at")) == stamp):
        return _safe(packet.get("cio_assessment"), 650)
    return ""


def decode_command_publication(snapshot, runtime) -> CommandPublication | None:
    """Extract only allowlisted shared-model fields and check the published priority rows.

    The HEL-035 integration embeds the canonical *shared model* via the legacy
    layout. It is not the delivered V2 Telegram/email text, and the legacy CIO
    or first, differently calculated regime block must never be substituted.
    """
    runtime = _map(runtime)
    silver = snapshot.get("XAGUSD")
    if (silver is None or silver.source_mode != "live" or not silver.runtime_id
            or runtime.get("runtime_id") != silver.runtime_id or runtime.get("target_instrument") != "XAGUSD"
            or runtime.get("runtime_version") != "HEL-035.runtime.1.0.0"):
        return None
    generated = _stamp(runtime.get("generated_at"))
    rows = [item for item in snapshot.values() if item.source_mode == "live" and _fresh_model(item)]
    if not rows or generated is None or not timedelta(0) <= silver.generated_at-generated <= timedelta(hours=12):
        return None
    stamp = max(item.evidence["directional_score"].published_at for item in rows)
    # Apps Script assembles the briefing from the current published score run.
    if not timedelta(0) <= generated-stamp <= timedelta(hours=2):
        return None
    integration = _map(runtime.get("integration"))
    if integration.get("target_instrument") != "XAGUSD":
        return None
    blocks = _blocks(integration.get("long_briefing"))
    if not _HEADINGS.issubset(blocks):
        return None
    priority = []
    for row in blocks["PRIORITY INSTRUMENTS:"]:
        match = _PRIORITY.fullmatch(row)
        if not match:
            continue
        rank, symbol, direction, score = match.groups()
        item = snapshot.get(symbol)
        if (int(rank) != len(priority)+1 or symbol in priority or item is None or not _fresh_model(item)
                or abs((item.evidence["directional_score"].published_at-stamp).total_seconds()) > 60
                or item.evidence["direction"].value != direction or _biased(item) is None
                or abs(_biased(item)-float(score.replace("−", "-"))) > .051):
            return None
        priority.append(symbol)
    if len(priority) != 3:
        return None
    agreement = regime = participation = ""
    for row in blocks["CONSENSUS STRENGTH"]:
        name, _, value = row.partition(":")
        if name == "Overall Agreement":
            agreement = _positive_pct(value.strip())
        elif name == "Market Regime":
            regime = _safe(value, 80)
        elif name == "Participation":
            participation = _safe(value, 80)
    if not agreement or not regime:
        return None
    rotation = ""
    raw_rotation = blocks["CAPITAL ROTATION WATCH"]
    if len(raw_rotation) > 1 and raw_rotation[0] == "Current Rotation:":
        rotation = raw_rotation[1]
    return CommandPublication(
        generated, stamp, regime, agreement, participation,
        next(iter(blocks["PRIMARY MARKET DRIVER"]), ""), rotation,
        tuple(blocks["CROSS-ASSET CONSENSUS"][:8]),
        tuple(line[2:] for line in blocks["CONTRADICTIONS:"] if line.startswith("- "))[:4],
        tuple(priority), _public_cio(runtime, generated, stamp),
    )


def yield_curve(readings):
    """Compare a matched FRED publication, not asynchronous rates or model scores."""
    short, long = readings.get("US2Y"), readings.get("US10Y")
    if (short is None or long is None or short.observed_on != long.observed_on or
            short.unit != "%" or long.unit != "%" or short.source != long.source or short.source != "FRED"):
        return None
    state = "stale" if "stale" in (short.state, long.state) else (
        "publication delay" if "publication_delay" in (short.state, long.state) else "published daily")
    return round((long.value-short.value)*100), short.observed_on, state


def _panel(title, text):
    return (f'<section class="hbe-panel"><h2>{escape(title)}</h2>'
            f'<p class="hbe-context">{escape(text or _UNAVAILABLE)}</p></section>')


def _section(title, text):
    st.html(_panel(title, text))


def _paired_sections(*panels):
    st.html('<div class="hbe-discovery-pair">' + "".join(_panel(*panel) for panel in panels) + "</div>")


def weekly_briefing_preview(item, *, runtime=None, events=()):
    """One dated, send-free Silver handoff for the V6 briefing previews and exports."""
    if item is None or item.instrument["id"] != "XAGUSD" or item.source_mode != "live":
        return ()
    from .workspace_structural import current, window, movement
    release = current(runtime)
    if not release or release.get("held"):
        return ()
    book = release["book"]
    row = book["instruments"]["XAGUSD"]
    through = row.get("through", book["through"])
    if through > item.generated_at.date().isoformat():
        return ()
    lines = [f"Silver · 24 trading hours · through {through}"]
    for side in ("bullish", "bearish"):
        w = row["patterns"]["24h"][side]["primary"]
        if w:
            lines.append(f"{side.title()} origin: {window(w)} · {movement(row, w['gross'])} typical · "
                         f"{movement(row, w['post'])} after confirmation")
    lines.append(f"Rotation: lower {window(row['balance']['lower'])} · upper {window(row['balance']['upper'])}")
    return tuple(lines)


def _weekly_briefing_section(lines):
    if lines:
        st.html('<section class="hbe-panel"><h2>Weekly Structural Anchor Intelligence</h2>'
                '<ul class="hbe-context">' + ''.join(f'<li>{escape(line)}</li>' for line in lines) + '</ul>'
                '<p class="hbe-context">XAGUSD · historical timing reference, not a forecast.</p>'
                '</section>')


def _link(symbol, name):
    url = urlencode({"view": "instrument", "instrument": symbol})
    return f'<a href="?{escape(url, quote=True)}" aria-label="Open {escape(symbol)} workspace"><strong>{escape(symbol)}</strong></a> · {escape(name)}'


def _open(symbols, callback, prefix):
    if symbols and callable(callback):
        for col, symbol in zip(st.columns(len(symbols)), symbols):
            with col:
                st.button(f"Open {symbol} workspace", on_click=callback, args=(symbol,),
                          key=f"v6_command_{prefix}_{symbol}", width="stretch")


def render_global_command(snapshot, *, runtime=None, frames=None, priorities=(), open_instrument=None):
    from .terminal_views import _intro, _table, _number_text, _date, _percent, _text, _direction, _state

    _intro("CROSS-MARKET BRIEFING", "Global Command Center",
           "Published market context and operator priorities. This is not a new score or a duplicate briefing engine.")
    if not snapshot:
        _section("Publication", "No canonical universe is attached.")
        return
    anchor = snapshot.get("XAGUSD") or next(iter(snapshot.values()))
    now, mode = anchor.generated_at, anchor.source_mode
    direct, published_at = _operational(runtime, now)
    context = decode_command_publication(snapshot, runtime)
    if context:
        st.caption(f"Shared Executive Briefing V2 model fields · {context.published_at:%d %b %Y %H:%M UTC}. "
                   "This is not a copy of the delivered message.")
    else:
        st.caption("No current shared-model publication matched the instrument readings. "
                   "Matching daily observations and canonical scores remain visible independently.")
    _paired_sections(
        ("Global market regime", f"{context.regime} · Participation: {context.participation or 'unavailable'}"
         if context else None),
        ("Cross-asset agreement", f"{context.agreement} modeled agreement. " + " · ".join(context.consensus)
         if context else None),
    )
    relations_day, _, packet = _latest_relationship(frames, now)
    macro = _map(_map(packet).get("macroConsensus"))
    score, count = macro.get("score"), macro.get("evaluated")
    if (context is None and type(count) is int and count > 0 and type(score) in (int, float)
            and isfinite(score) and 0 <= score <= 100):
        st.caption(f"Separate published relationship diagnostic: {score:g}/100 · "
                   f"{relations_day or 'date unavailable'}. Derived-score evidence, not the V2 agreement reading.")
    _section("Monetary conditions", "Dated Treasury, real-yield and volatility readings. The curve uses matched publication dates.")
    publications = _daily_readings(frames, direct, now, mode)
    records = [(_text(row.label), _text(row.display), _text(row.observed_on.isoformat()), _text(row.state_label))
               for row in publications.values()]
    if curve := yield_curve(publications):
        value, observed, status = curve
        records.append(("U.S. 2s10s curve", f"{value:+d} bp", observed.isoformat(), _text(status)))
    if records:
        _table("Dated monetary observations", ("Series", "Reference", "Observation date", "Qualification"), tuple(records))
        if not curve:
            st.caption("2s10s unavailable: synchronized Treasury reference legs are not both present.")
    else:
        st.info("No qualified dated yield or volatility observation is available.")
    dollar = snapshot.get("DXY")
    _section("Dollar conditions", f"DXY model {_biased(dollar):+.1f}/10 · not a spot quote."
             if dollar and _fresh_model(dollar) and _biased(dollar) is not None else None)
    _paired_sections(
        ("Primary market drivers", context.driver if context else None),
        ("Capital rotation", (context.rotation + " · published modeled alignment, not measured flows.")
         if context and context.rotation else None),
    )
    contradictions = context.contradictions if context else tuple(
        f"{key}: published contradiction factors: " +
        ", ".join(d["factor"] for d in item.evidence["material_contradictions"].value[:2] if _map(d).get("factor"))
        for key, item in snapshot.items() if _fresh_model(item) and item.evidence["material_contradictions"].value
    )[:4]
    _section("Material contradictions", " · ".join(contradictions))
    changes = [(key, item, _map(item.evidence["material_changes"].value))
               for key, item in snapshot.items() if _fresh_model(item)
               and item.evidence["material_changes"].status is EvidenceStatus.MODELED
               and _map(item.evidence["material_changes"].value).get("material") is True]
    _section("Material changes", "Published strength changes below are model points, not price returns."
             if changes else "None flagged among available publications; unavailable is not unchanged.")
    if changes:
        _table("Published material readings", ("Instrument", "Calibrated strength change"),
               ((_link(key, item.instrument["name"]), _number_text(row.get("calibrated_strength_delta"), signed=True, suffix=" pts"))
                for key, item, row in changes))
    _section("Priority instruments", "Published priority order from the shared model." if context else None)
    if context:
        _open(context.priorities, open_instrument, "published")
        _table("Published priority instruments", ("Instrument", "Calibrated bias"),
               ((_link(key, snapshot[key].instrument["name"]),
                 _number_text(_biased(snapshot[key]), signed=True, suffix="/10")) for key in context.priorities))
    personal = tuple(key for key in owner_priorities(priorities) if key in snapshot)
    if personal:
        _section("Owner priorities", "Silver is permanent. Other pins are session-only and do not modify scores or model order.")
        for start in range(0, len(personal), 3):
            _open(personal[start:start+3], open_instrument, "personal")
        if not callable(open_instrument):
            st.html("<p>" + " · ".join(_link(key, snapshot[key].instrument["name"]) for key in personal) + "</p>")
    events, calendar_state, note, through, _ = _calendar("US10Y", direct, published_at, now)
    _section("High-impact calendar", note + (f" Coverage through {through:%d %b %Y}." if through else ""))
    st.caption("Coverage is limited to the published official U.S. schedule, not a global central-bank calendar.")
    if events:
        _table("Official U.S. catalysts", ("Event", "Date", "ET time", "Transmission channel", "Status"),
               ((_text(event.label), _text(event.date.isoformat()), _text(event.clock_et), _text(event.channel),
                 _text(event.status)) for event in events))
    elif calendar_state == "covered":
        st.caption("No eligible event listed in the covered window.")
    _weekly_briefing_section(weekly_briefing_preview(snapshot.get("XAGUSD"), runtime=runtime))
    _section("Chief Investment Officer assessment", context.cio if context and context.cio else
             "The delivered Executive Briefing V2 CIO assessment is not exposed in this read-only source. "
             "No substitute narrative was generated.")
    _table("Universe readings", ("Instrument", "Direction", "Calibrated bias", "Confidence", "Evidence", "Score published"),
           ((_link(key, item.instrument["name"]),
             _direction(item.evidence["direction"].value if _fresh_model(item) else None,
                        status=item.evidence["directional_score"].status.value),
             _number_text(_biased(item) if _fresh_model(item) else None, signed=True, suffix="/10"),
             _percent(item.evidence["confidence"].value if _fresh_model(item) else None),
             _state(item.evidence["directional_score"].status.value),
             _text(_date(item.evidence["directional_score"].published_at))) for key, item in snapshot.items()))
