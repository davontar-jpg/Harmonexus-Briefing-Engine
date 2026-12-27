"""Opt-in V6 application shell. Production Streamlit still starts at app.py."""
from html import escape
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
from time import monotonic

import streamlit as st

from hbe_v6.acquisition_publication import load_market_references
from hbe_v6.archive_intelligence import merge_archive
from hbe_v6.cio_workspace import (
    hydrate_owner_preferences, owner_gate, persist_owner_preferences, render_cio_workspace,
)
from hbe_v6.intelligence_exports import export_reference, render_export_button
from hbe_v6.reference_workspace import render_reference_directory, render_reference_workspace
from hbe_v6.release_entry import RELEASE_VERSION, ROLLBACK_URL_QUERY
from hbe_v6.registry import load_registry
from hbe_v6.terminal_instrument import render_instrument
from hbe_v6.terminal_navigation import (
    DESTINATIONS, FAVORITE_KEY, FLAGSHIP, GROUPS, INSTRUMENT_KEY, NAV_KEY, PRIORITY_KEY, RECENT_KEY,
    find_instruments, note_recent, owner_priorities, parse_route, reading_label, terminal_registry,
)
from hbe_v6.terminal_source import SOURCE_REFRESH_SECONDS, acquire_source, requested_fixture, workspace_refresh_due
from hbe_v6.terminal_views import render_destination, terminal_archive_index
from hbe_v6.terminal_visual import apply_terminal_visuals

_SEARCH_KEY = "hbe_instrument_search"
_SEARCH_SELECTED = "hbe_search_selected"
_SOURCE_RENDERED_AT = "hbe_source_rendered_at"
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


def _sync_url():
    values = {"view": st.session_state[NAV_KEY], "instrument": st.session_state[INSTRUMENT_KEY]}
    if all(st.query_params.get(key) == value for key, value in values.items()):
        return
    params = {key: st.query_params.get_all(key) for key in st.query_params if key not in values}
    st.query_params.from_dict({**params, **values})


def _remember_active():
    if st.session_state[NAV_KEY] == "instrument":
        state = st.session_state
        state[RECENT_KEY] = note_recent(state[RECENT_KEY], state[INSTRUMENT_KEY])


def _switch_destination():
    _remember_active()
    _sync_url()


def _open_instrument(symbol, from_search=False):
    st.session_state[INSTRUMENT_KEY] = symbol
    st.session_state[NAV_KEY] = "instrument"
    if from_search:
        st.session_state[_SEARCH_KEY] = ""
        st.session_state[_SEARCH_SELECTED] = True
    _remember_active()
    _sync_url()


def _toggle_favorite():
    symbol = st.session_state[INSTRUMENT_KEY]
    favorites = st.session_state[FAVORITE_KEY]
    st.session_state[FAVORITE_KEY] = (
        tuple(key for key in favorites if key != symbol) if symbol in favorites else (*favorites, symbol)
    )


def _requested_private_archive(argv, listen_address, *, fixture=False):
    prefixes = "--private-silver-history="
    paths = [argument[len(prefixes):] for argument in argv if argument.startswith(prefixes)]
    if not paths:
        return None
    if len(paths) != 1 or not paths[0].strip() or fixture or listen_address not in _LOOPBACK:
        raise ValueError("Private Silver history requires one explicit archive path and a loopback-only, non-fixture server.")
    return Path(paths[0]).expanduser()


@st.cache_data(ttl=300, max_entries=4, show_spinner="Reading the authorized local Silver archive…")
def _local_archive_series(path, as_of):
    from hbe_v6.workspace_auction import read_private_silver_history
    return read_private_silver_history(path, as_of=as_of, private_display_authorized=True)


def _workspace_series(item, private_archive):
    from hbe_v6.workspace_auction import fixture_candle_series
    if item.source_mode == "fixture":
        return fixture_candle_series(item)
    if private_archive is None or item.instrument["id"] != "XAGUSD":
        return ()
    try:
        return _local_archive_series(private_archive, item.generated_at.replace(minute=0, second=0, microsecond=0))
    except (OSError, ValueError):
        st.warning("The authorized local archive could not be validated. No candles were loaded.")
        return ()


@st.fragment(run_every=SOURCE_REFRESH_SECONDS)
def _refresh_open_workspace():
    # Full user-driven renders reset the timer. Only an idle open non-fixture
    # workspace repaints on the cache cadence; no read runs in a closed tab.
    if workspace_refresh_due(st.session_state[_SOURCE_RENDERED_AT], monotonic()):
        st.rerun()


def _initialize_navigation():
    view, symbol, invalid = parse_route(st.query_params)
    if NAV_KEY not in st.session_state:
        st.session_state[NAV_KEY] = view
        st.session_state[INSTRUMENT_KEY] = symbol
        st.session_state[RECENT_KEY] = ()
        st.session_state[FAVORITE_KEY] = ()
        _remember_active()
    elif st.session_state[INSTRUMENT_KEY] not in terminal_registry():
        st.session_state[INSTRUMENT_KEY] = FLAGSHIP
        _sync_url()
        invalid = True
    return invalid


def _instrument_button(symbol, snapshot, scope):
    if symbol in snapshot:
        name = load_registry()[symbol].name
        reading = reading_label(snapshot[symbol])
    else:
        row = load_market_references().get(symbol)
        if row is None:
            return
        name = row.instrument.name
        reading = ("Dated reference history" if row.status(datetime.now(timezone.utc)).startswith("Research only") else
                   "Published reference")
    selected = st.session_state[NAV_KEY] == "instrument" and st.session_state[INSTRUMENT_KEY] == symbol
    label = f"{symbol} · {reading}"
    if scope == "search":
        label = f"{symbol} · {name} · {reading}"
    return st.button(
        label, key=f"hbe_instrument_{scope}_{symbol}", type="primary" if selected else "secondary",
        help=f"{name}. {reading}{'. Currently selected.' if selected else '.'}",
        width="stretch", on_click=_open_instrument, args=(symbol, scope == "search"),
    )


@st.fragment
def _quick_search(snapshot):
    if st.session_state.pop(_SEARCH_SELECTED, False):
        # The search widget reruns independently. A selected instrument must
        # also refresh the primary workspace and directory, not only the search.
        st.rerun()
    query = st.text_input("Find an instrument", key=_SEARCH_KEY, placeholder="Symbol or instrument name",
                          max_chars=80)
    if not query.strip():
        return
    matches = find_instruments(query)
    if not matches:
        st.caption("No instruments match this search.")
        return
    st.caption(f"{len(matches)} {'match' if len(matches) == 1 else 'matches'} · select to open briefing")
    for symbol in matches[:8]:
        _instrument_button(symbol, snapshot, "search")
    if len(matches) > 8:
        st.caption("Showing the first eight matches. Refine the query to narrow the directory.")


def _sidebar(snapshot, *, hosted=False):
    registry = load_registry()
    with st.sidebar:
        st.html('<div class="hbe-nav-identity"><span class="hbe-eyebrow">Harmonexus</span>'
                '<strong>Terminal directory</strong></div>')
        with st.container(key="hbe_terminal_nav"):
            st.radio("Workspaces", tuple(DESTINATIONS), format_func=DESTINATIONS.__getitem__,
                     key=NAV_KEY, on_change=_switch_destination)
            if hosted:
                st.link_button("Legacy dashboard", ROLLBACK_URL_QUERY, width="stretch")
        with st.container(key="hbe_terminal_directory"):
            st.html('<h2 class="hbe-directory-heading">Instrument directory</h2>')
            st.caption("FLAGSHIP · SILVER")
            _instrument_button(FLAGSHIP, snapshot, "flagship")
            with st.expander("Owner priorities"):
                st.multiselect("Temporary priority instruments", [key for key in terminal_registry() if key != FLAGSHIP],
                               key=PRIORITY_KEY, max_selections=6)
                st.caption("Silver remains pinned. These session preferences do not change the model.")
            available = terminal_registry()
            favorites = tuple(key for key in st.session_state[FAVORITE_KEY] if key in available)
            with st.expander(f"Favorites · {len(favorites)}", expanded=bool(favorites)):
                if not favorites:
                    st.caption("Add an instrument from its briefing to keep it here for this session.")
                for symbol in favorites:
                    _instrument_button(symbol, snapshot, "favorites")
            recents = tuple(key for key in st.session_state[RECENT_KEY]
                            if key in available and key not in favorites and key != FLAGSHIP)
            with st.expander(f"Recently viewed · {len(recents)}"):
                if not recents:
                    st.caption("Open an instrument to add it to your recent list.")
                for symbol in recents:
                    _instrument_button(symbol, snapshot, "recents")
            for group, members in GROUPS.items():
                symbols = [key for key, item in registry.items() if item.asset_class in members and key != FLAGSHIP]
                with st.expander(f"{group} · {len(symbols)}"):
                    for symbol in symbols:
                        _instrument_button(symbol, snapshot, "directory")
            if references := load_market_references():
                with st.expander(f"Independent references · {len(references)}"):
                    st.caption("Dated levels and historical context. No calibrated score.")
                    for symbol in references:
                        _instrument_button(symbol, snapshot, "reference")
            st.html('<p class="hbe-directory-note">Decision support / No execution</p>')


def _header(source, route):
    label, state = source.health
    stamp = source.latest_publication
    timestamp = stamp.strftime("Published %d %b %Y · %H:%M UTC") if stamp else "Not published"
    publication = (f'<time datetime="{stamp.isoformat()}">{escape(timestamp)}</time>' if stamp
                   else escape(timestamp))
    mode = "LOCAL PREVIEW · SYNTHETIC" if source.fixture else f"V{RELEASE_VERSION} · READ-ONLY TERMINAL"
    with st.container(key="hbe_terminal_header"):
        st.html(
            '<header class="hbe-masthead" id="hbe-terminal-top" aria-label="Terminal command bar">'
            '<div class="hbe-brand"><span class="hbe-mark" aria-hidden="true">H</span>'
            '<div><span class="hbe-brand-name">Harmonexus</span>'
            '<span class="hbe-brand-subtitle">Institutional Intelligence</span></div></div>'
            '<div class="hbe-workspace"><span class="hbe-eyebrow">Active workspace</span>'
            f'<strong>{escape(DESTINATIONS[route])}</strong></div>'
            '<div class="hbe-header-meta">'
            f'<span class="hbe-eyebrow">{escape(mode)}</span>'
            f'<span class="hbe-numeric">{publication}</span>'
            f'<span class="hbe-state hbe-state--{state}" role="status">{escape(label)}</span></div></header>'
        )
        with st.container(key="hbe_terminal_search"):
            _quick_search(source.instruments)


def _archive_index(source, owner_store):
    index = terminal_archive_index(source.instruments, source.history)
    if owner_store is None:
        return index
    from hbe_v6.archive_store import load_local_archive

    try:
        return merge_archive(index, load_local_archive(owner_store=owner_store, as_of=datetime.now(timezone.utc)))
    except (OSError, ValueError, sqlite3.Error):
        st.warning("The private retained archive could not be verified. The workbook view is unchanged.")
        return index


def _retain_workbook_history(source, owner_store):
    if owner_store is None or source.fixture or source.history is None:
        return
    if st.button("Retain current workbook history locally", key="_hbe_cio_capture_archive"):
        from hbe_v6.archive_store import capture_local_archive

        try:
            result = capture_local_archive(terminal_archive_index(source.instruments, source.history),
                                           owner_store=owner_store, as_of=datetime.now(timezone.utc))
        except (OSError, ValueError, sqlite3.Error):
            st.warning("The private retained archive could not complete that capture.")
        else:
            st.success(f"{result.captured:,} new publications retained · {result.unchanged:,} already held · "
                       f"{result.conflicts:,} conflicts quarantined. No workbook data was changed.")


def main(*, hosted=False):
    st.set_page_config(page_title="Harmonexus | Intelligence Terminal", layout="wide", initial_sidebar_state="auto")
    apply_terminal_visuals(st)
    invalid_link = _initialize_navigation()
    argv = () if hosted else sys.argv[1:]
    try:
        fixture = None if hosted else requested_fixture()
    except ValueError:
        st.error("Unknown preview scenario. Use base, stale, failure, or empty.")
        st.stop()
    try:
        private_archive = _requested_private_archive(argv, st.get_option("server.address"), fixture=bool(fixture))
    except ValueError as error:
        st.error(str(error))
        st.stop()
    owner = owner_gate(argv, st.get_option("server.address"), fixture=bool(fixture))
    hydrate_owner_preferences(owner.store)
    if owner.store is None:
        private_archive = None
    if owner.store is not None:
        _remember_active()
    st.session_state[_SOURCE_RENDERED_AT] = monotonic()
    source = acquire_source(fixture)
    from hbe_v6.wei_publication import bind_week
    edition = bind_week(source.runtime)
    references = load_market_references()
    route, symbol = st.session_state[NAV_KEY], st.session_state[INSTRUMENT_KEY]
    _header(source, route)
    _sidebar(source.instruments, hosted=hosted)
    persist_owner_preferences(owner.store)
    if invalid_link:
        st.html('<p class="hbe-empty" role="status">Instrument link not recognized. '
                'Use the directory to open a supported briefing.</p>')
    if source.connection != "ready":
        detail = ("The canonical workbook could not be read. Market readings are withheld; no sample values "
                  "are substituted." if source.connection == "provider_failure" else
                  "No authorized workbook connection is configured for this launch. No market values are shown "
                  "from the scored universe. Published reference series are read independently.")
        st.html(f'<p class="hbe-empty" role="status">{escape(detail)}</p>')
    with st.container(key="hbe_terminal_body"):
        if route == "instrument":
            if symbol in references:
                from hbe_v6.workspace_structural import render_structural
                render_structural(symbol, runtime=source.runtime)
                render_reference_workspace(references[symbol])
                from hbe_v6.workspace_weekly_extremes import render_weekly_instrument
                render_weekly_instrument(symbol)
                render_export_button(export_reference(references[symbol]), key=f"v6_reference_export_{symbol}",
                                     label="Download reference briefing")
            else:
                item = source.instruments[symbol]
                render_instrument(item, universe=source.instruments, runtime=source.runtime,
                                  frames=source.workspace_frames,
                                  series_loader=lambda item: _workspace_series(item, private_archive))
                with st.expander("Archived thesis evolution", key=f"v6_thesis_{symbol}", on_change="rerun") as thesis:
                    if thesis.open:
                        from hbe_v6.archive_views import render_instrument_timeline
                        render_instrument_timeline(_archive_index(source, owner.store), symbol, disclosure=False)
            favorite = symbol in st.session_state[FAVORITE_KEY]
            st.button(f"{'Remove from' if favorite else 'Add to'} favorites · {symbol}",
                      key="hbe_toggle_favorite", on_click=_toggle_favorite)
        elif route == "structural":
            from hbe_v6.workspace_structural import directory
            directory(terminal_registry(), source.runtime)
        elif route == "weekly-extremes":
            from hbe_v6.workspace_weekly_extremes import render_weekly_directory
            render_weekly_directory(terminal_registry())
        elif route == "cio":
            _retain_workbook_history(source, owner.store)
            index = _archive_index(source, owner.store) if owner.store is not None else None
            render_cio_workspace(owner, source.instruments, active_id=symbol, runtime=source.runtime,
                                 frames=source.workspace_frames, archive_rows=index.records if index else (),
                                 on_open=_open_instrument)
        else:
            pins = owner_priorities(st.session_state.get(PRIORITY_KEY, ()))
            render_destination(DESTINATIONS[route], source.instruments, history=source.history, active_id=symbol,
                               runtime=source.runtime, frames=source.workspace_frames,
                               priorities=pins, on_open=_open_instrument,
                               archive_index=_archive_index(source, owner.store) if route == "archive" else None)
            if route == "observatory":
                from hbe_v6.workspace_structural import render_cycle
                render_cycle(source.runtime, edition)
            if route in ("radar", "observatory"):
                render_reference_directory(references, ledger=route == "observatory", priorities=pins)
        st.html('<p class="hbe-terminal-end"><a href="#hbe-terminal-top">Back to workspace header</a></p>')
    if route in ("instrument", "command", "radar", "compare") and not source.fixture and source.connection != "not_configured":
        _refresh_open_workspace()


if __name__ == "__main__":
    main()
