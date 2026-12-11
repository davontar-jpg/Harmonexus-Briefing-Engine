"""Opt-in local-owner CIO workspace. Never used by the hosted score engine."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hmac import compare_digest, digest
import json
from math import isfinite
import os
from pathlib import Path
import re
import secrets
import sqlite3
from threading import Lock, RLock
from time import monotonic
from urllib.parse import urlsplit

import streamlit as st

from security_redaction import redact_text
from .archive_intelligence import ArchiveKind, ArchiveRecord, export_archive_record, restore_archive_record
from .terminal_navigation import FAVORITE_KEY, FLAGSHIP, PRIORITY_KEY, RECENT_KEY, owner_priorities, terminal_registry

OWNER_PASSWORD_ENV = "HBE_CIO_PASSWORD"
OWNER_FLAG = "--private-cio"
_REPO = Path(__file__).resolve().parents[1]
_PRIVATE = _REPO / ".secrets" / "cio-workspace"
_DB = _PRIVATE / "workspace.sqlite3"
_BIND = frozenset({"127.0.0.1", "::1"})
_HOSTS = _BIND | {"localhost"}
_AUTH = "_hbe_cio_ephemeral_auth"
_HYDRATED = "_hbe_cio_preferences_hydrated"
_PASSWORD_WIDGET = "_hbe_cio_unlock_entry"
_POSITION = "_hbe_cio_session_position"
_AUTH_MESSAGE = "_hbe_cio_auth_notice"
_LEASE_SECONDS = 8 * 3600
_AUTH_KEY = secrets.token_bytes(32)
_FAILURES = deque()
_RATE_LOCK = Lock()
_SQL_LOCK = RLock()
_PREFERENCES = {FAVORITE_KEY: ("favorites", 25, None), PRIORITY_KEY: ("priorities", 6, 7),
                RECENT_KEY: ("recent", 5, 45)}
_CAP = {"note": (80, 365), "snapshot": (120, 730), "research": (20, 730)}
_RESEARCH = {
    "silver-temporal": "Silver temporal behavior and historical coverage",
    "silver-trends": "Silver trend-preservation and historical retracement study",
    "silver-analog": "Silver retained historical analog evaluations",
}
_SQL = """
CREATE TABLE IF NOT EXISTS preference (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_item (
    category TEXT NOT NULL, id TEXT NOT NULL, saved_at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (category, id)
);
"""


def _stamp(now=None):
    value = now or datetime.now(timezone.utc)
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError("Owner workspace requires an explicitly zoned clock.")
    return value.astimezone(timezone.utc)


def _symbols(values, limit, *, allow_flagship=True):
    if not isinstance(values, (list, tuple)):
        return ()
    known = terminal_registry()
    return tuple(dict.fromkeys(key for key in values if isinstance(key, str) and key in known
                               and (allow_flagship or key != FLAGSHIP)))[:limit]


def _text_note(value):
    if not isinstance(value, str):
        raise ValueError("Write a note of 1–1,200 characters without credentials or contact details.")
    cleaned = value.strip()
    passphrase = os.environ.get(OWNER_PASSWORD_ENV, "")
    if (not 1 <= len(cleaned) <= 1200 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", cleaned)
            or redact_text(cleaned, (passphrase,)) != cleaned):
        raise ValueError("Write a note of 1–1,200 characters without credentials or contact details.")
    return cleaned


def _category(name):
    if not isinstance(name, str) or name not in _CAP:
        raise ValueError("Unsupported saved item type.")
    return _CAP[name]


def _bounded_number(value, low, high):
    return value if type(value) in (float, int) and isfinite(value) and low <= value <= high else None


def _snapshot_value(row, *, now):
    """Only copy point-in-time derived fields; a saved reading never follows later revisions."""
    if not isinstance(row, ArchiveRecord) or row.kind is ArchiveKind.FIXTURE:
        raise ValueError("No qualified dated snapshot is available to save.")
    payload = export_archive_record(row)
    if restore_archive_record(payload, as_of=now) is None:
        raise ValueError("No qualified dated snapshot is available to save.")
    return payload


class OwnerStore:
    """Small, local SQLite store; UI access is provided solely by the auth gate."""

    def __init__(self, path: Path | None = None):
        self._path = Path(path) if path is not None else _DB

    def _validate_path(self):
        if self._path == _DB and not self._path.resolve().is_relative_to(_REPO / ".secrets"):
            raise ValueError("Private storage resolves outside its approved location.")
        if self._path.is_symlink():
            raise ValueError("The private workspace is not a regular storage location.")

    @contextmanager
    def _database(self):
        with _SQL_LOCK:
            self._validate_path()
            self._path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
            # Reserve the file with restrictive permission on POSIX. On
            # Windows the existing private user-profile ACL is inherited.
            if not self._path.exists():
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                try:
                    fd = os.open(self._path, flags, 0o600)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
            db = sqlite3.connect(self._path, timeout=5)
            try:
                db.execute("PRAGMA secure_delete=ON")
                db.executescript(_SQL)
                with db:
                    yield db
            finally:
                db.close()

    @staticmethod
    def _prune(db, now):
        for _, (name, _, days) in _PREFERENCES.items():
            if days is not None:
                db.execute("DELETE FROM preference WHERE key=? AND updated<?", (name, (now-timedelta(days=days)).isoformat()))
        for name, (maximum, days) in _CAP.items():
            db.execute("DELETE FROM saved_item WHERE category=? AND saved_at<?",
                       (name, (now-timedelta(days=days)).isoformat()))
            db.execute("""DELETE FROM saved_item WHERE category=? AND id NOT IN (
                       SELECT id FROM saved_item WHERE category=? ORDER BY saved_at DESC, id LIMIT ?)""",
                       (name, name, maximum))

    def preferences(self, *, now=None):
        now = _stamp(now)
        if not self._path.exists():
            return {}
        with self._database() as db:
            self._prune(db, now)
            rows = {name: json.loads(value) for name, value in db.execute("SELECT key, value FROM preference")}
        return {key: _symbols(rows[name], count, allow_flagship=key != PRIORITY_KEY)
                for key, (name, count, _) in _PREFERENCES.items() if name in rows}

    def save_preferences(self, state, *, now=None):
        now = _stamp(now)
        values = {name: _symbols(state[key], count, allow_flagship=key != PRIORITY_KEY)
                  for key, (name, count, _) in _PREFERENCES.items() if key in state}
        if not self._path.exists() and not any(values.values()):
            return
        with self._database() as db:
            self._prune(db, now)
            latest = dict(db.execute("SELECT key, value FROM preference"))
            for name, value in values.items():
                if not value:
                    db.execute("DELETE FROM preference WHERE key=?", (name,))
                elif latest.get(name) != (encoded := json.dumps(value)):
                    db.execute("INSERT OR REPLACE INTO preference VALUES (?,?,?)", (name, encoded, now.isoformat()))

    def _save(self, category, identifier, payload, now):
        _category(category)
        with self._database() as db:
            self._prune(db, now)
            db.execute("INSERT OR IGNORE INTO saved_item VALUES (?,?,?,?)",
                       (category, identifier, now.isoformat(), json.dumps(payload, allow_nan=False)))
            self._prune(db, now)

    def save_note(self, symbol, text, *, now=None):
        if not isinstance(symbol, str) or symbol not in terminal_registry():
            raise ValueError("Choose a registered instrument.")
        now = _stamp(now)
        identifier = secrets.token_hex(12)
        self._save("note", identifier, {"instrument": symbol, "text": _text_note(text)}, now)
        return identifier

    def save_research(self, identifier, *, now=None):
        if not isinstance(identifier, str) or identifier not in _RESEARCH:
            raise ValueError("Unknown approved research reference.")
        self._save("research", identifier, {}, _stamp(now))

    def save_snapshot(self, row, *, now=None):
        now = _stamp(now)
        payload = _snapshot_value(row, now=now)
        self._save("snapshot", payload["snapshot_id"], payload, now)

    def items(self, category, *, now=None):
        maximum, _ = _category(category)
        if not self._path.exists():
            return ()
        now = _stamp(now)
        with self._database() as db:
            self._prune(db, now)
            rows = db.execute("""SELECT id, saved_at, payload FROM saved_item WHERE category=?
                               ORDER BY saved_at DESC, id LIMIT ?""", (category, maximum)).fetchall()
        result = []
        for key, stamp, payload in rows:
            try:
                if not isinstance(key, str) or not isinstance(payload, str) or len(payload) > 20_000:
                    continue
                saved_at = _stamp(datetime.fromisoformat(stamp))
                entry = json.loads(payload)
                if saved_at > now or not isinstance(entry, dict):
                    continue
                if category == "note":
                    if (not re.fullmatch(r"[a-f0-9]{24}", key) or set(entry) != {"instrument", "text"}
                            or entry["instrument"] not in terminal_registry()):
                        continue
                    entry = {"instrument": entry["instrument"], "text": _text_note(entry["text"])}
                elif category == "research":
                    if key not in _RESEARCH or entry:
                        continue
                else:
                    proof = restore_archive_record(entry, as_of=saved_at)
                    if proof is None or proof.snapshot_id != key or proof.kind is ArchiveKind.FIXTURE:
                        continue
                result.append((key, saved_at, entry))
            except (ValueError, TypeError, OverflowError, RecursionError):
                continue
        return tuple(result)

    def delete(self, category, identifier):
        _category(category)
        if self._path.exists():
            with self._database() as db:
                db.execute("DELETE FROM saved_item WHERE category=? AND id=?", (category, identifier))


@dataclass(frozen=True)
class OwnerGate:
    enabled: bool
    store: OwnerStore | None = None
    notice: str = ""


def _local_request(headers):
    headers = {str(key).lower(): value for key, value in headers.items()}
    if any(key.startswith("x-forwarded") or key in ("forwarded", "via", "x-original-host", "x-real-ip")
           for key in headers):
        return False
    raw = headers.get("host")
    if not isinstance(raw, str) or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", raw.lower()):
        return False
    try:
        host = urlsplit("//" + raw)
        if host.port == 0:
            return False
        origin = headers.get("origin")
        if origin is not None:
            parsed = urlsplit(origin)
            if (parsed.scheme not in ("http", "https") or parsed.netloc.casefold() != raw.casefold()
                    or parsed.hostname not in _HOSTS or parsed.path or parsed.query or parsed.fragment):
                return False
    except (TypeError, ValueError):
        return False
    return headers.get("sec-fetch-site") not in ("cross-site", "same-site")


def _token(password):
    return digest(_AUTH_KEY, password.encode("utf-8"), "sha256")


def _password():
    value = os.environ.get(OWNER_PASSWORD_ENV)
    return value if value and 16 <= len(value) <= 256 and all(char.isprintable() for char in value) else None


def _clear_owner():
    state = st.session_state
    if state.pop(_HYDRATED, None):
        for name in _PREFERENCES:
            state.pop(name, None)
    for name in tuple(state):
        if name.startswith("_hbe_cio_"):
            state.pop(name, None)
    # The ordinary V6 shell expects the sidebar collection keys on every render.
    state.setdefault(FAVORITE_KEY, ())
    state.setdefault(RECENT_KEY, ())


@st.fragment(run_every=60)
def _owner_lease_watch():
    current = st.session_state.get(_AUTH)
    if current and monotonic() >= current[1]:
        _clear_owner()
        st.rerun()


def owner_gate(argv, listen_address, *, fixture=False):
    """Check explicit local configuration and browser session before instantiating a store."""
    if OWNER_FLAG not in argv:
        if st.session_state.get(_AUTH):
            _clear_owner()
        return OwnerGate(False, notice="Private CIO is disabled on this launch.")
    if fixture or listen_address not in _BIND or argv.count(OWNER_FLAG) != 1 or not _local_request(st.context.headers):
        if st.session_state.get(_AUTH):
            _clear_owner()
        return OwnerGate(False, notice="Private CIO requires an unproxied loopback browser on an explicitly local, non-fixture launch.")
    password = _password()
    if password is None:
        if st.session_state.get(_AUTH):
            _clear_owner()
        return OwnerGate(False, notice="Private CIO is not configured with a valid local owner passphrase.")
    current = st.session_state.get(_AUTH)
    if current and current[1] > monotonic() and compare_digest(current[0], _token(password)):
        _owner_lease_watch()
        return OwnerGate(True, OwnerStore())
    if current:
        _clear_owner()
    return OwnerGate(True)


def _unlock():
    state = st.session_state
    candidate = state.get(_PASSWORD_WIDGET, "")
    state[_PASSWORD_WIDGET] = ""
    password = _password()
    now = monotonic()
    # A local attacker cannot get an unlimited guess budget by opening tabs.
    with _RATE_LOCK:
        while _FAILURES and now - _FAILURES[0] >= 300:
            _FAILURES.popleft()
        if len(_FAILURES) >= 5:
            state[_AUTH_MESSAGE] = "Private CIO unlock is temporarily rate limited."
        elif (password is None or not isinstance(candidate, str) or not 16 <= len(candidate) <= 256
              or not compare_digest(_token(candidate), _token(password))):
            _FAILURES.append(now)
            state[_AUTH_MESSAGE] = "Private CIO unlock failed."
        else:
            _FAILURES.clear()
            state[_AUTH] = (_token(password), now + _LEASE_SECONDS)
            state.pop(_AUTH_MESSAGE, None)


def hydrate_owner_preferences(store):
    """Call before rendering navigation widgets, only with the gated store."""
    state = st.session_state
    if store is None or state.get(_HYDRATED):
        return
    try:
        for name, values in store.preferences().items():
            state[name] = list(values) if name == PRIORITY_KEY else values
        state[_HYDRATED] = True
    except (OSError, ValueError, sqlite3.Error):
        st.warning("Private CIO preferences could not be loaded.")


def persist_owner_preferences(store):
    """Make sidebar changes durable without touching public score/briefing state."""
    state = st.session_state
    if store is None or not state.get(_HYDRATED):
        return
    try:
        store.save_preferences(state)
    except (OSError, ValueError, sqlite3.Error):
        st.warning("Private CIO preferences could not be saved.")


def _catalysts(universe, instrument_ids, runtime, frames):
    from .workspace_macro import build_workspace_macro

    events = {}
    for key in instrument_ids:
        item = universe.get(key)
        if item is None or item.source_mode != "live":
            continue
        section = build_workspace_macro(item, universe, runtime=runtime, frames=frames)
        if section.calendar_state not in ("covered", "coverage_ending"):
            continue
        for event in section.calendar:
            if (event.status != "scheduled" or event.at is None or event.at < item.generated_at
                    or section.calendar_through is None or event.date > section.calendar_through
                    or event.channel == "U.S. cash-market session"):
                continue
            labels = events.setdefault((event.at, event.label), (event, []))[1]
            labels.append(key)
    return tuple(events[key] for key in sorted(events)[:8])


def _render_saved(store, category, on_open=None):
    saved = store.items(category)
    if not saved:
        st.caption("Nothing saved yet.")
    for identifier, saved_at, payload in saved:
        if category == "note":
            st.caption(f"{payload['instrument']} · {saved_at:%Y-%m-%d %H:%M UTC}")
            st.text(payload["text"])
        elif category == "research":
            st.text(_RESEARCH.get(identifier, "Unavailable research reference"))
            if callable(on_open) and identifier in _RESEARCH:
                st.button("Open Silver research workspace", key=f"_hbe_cio_open_research_{identifier}",
                          on_click=on_open, args=(FLAGSHIP,))
        else:
            published = datetime.fromisoformat(payload["published_at"])
            st.text(f"{payload['instrument']} · {published:%Y-%m-%d %H:%M UTC} · {payload['kind']} · "
                    f"direction: {payload['direction'] or 'Unavailable'} · "
                    f"conviction: {payload['conviction'] if payload['conviction'] is not None else 'Unavailable'} · "
                    f"confidence: {payload['confidence'] if payload['confidence'] is not None else 'Unavailable'}")
            st.text(f"Snapshot ID: {identifier} · Source: {payload.get('source') or 'Unavailable'}")
        if st.button("Remove saved item", key=f"_hbe_cio_remove_{category}_{identifier}"):
            store.delete(category, identifier)
            st.rerun()


def _render_position(instruments, active_id):
    with st.expander("Optional position context · session only"):
        st.caption("Manual analytical context only. Never written to disk or used to change scores or protective levels.")
        with st.form("_hbe_cio_position_form", clear_on_submit=True):
            symbol = st.selectbox("Position instrument", instruments,
                                  index=instruments.index(active_id) if active_id in instruments else 0)
            side = st.selectbox("Position side", ("Long", "Short"))
            price = st.number_input("Manual entry price", value=None, placeholder="Optional")
            entry = st.text_input("Entry time (include UTC offset)", max_chars=42)
            horizon = st.selectbox("Holding horizon", ("Intraday", "Multi-day", "Multi-week", "Long-term"))
            references = st.text_input("User-defined levels (native units, comma separated)", max_chars=100)
            if st.form_submit_button("Set session context"):
                try:
                    if entry and not _stamp(datetime.fromisoformat(entry)) <= _stamp():
                        raise ValueError
                    if price is not None and _bounded_number(price, -1e8, 1e8) is None:
                        raise ValueError
                    levels = tuple(float(part.strip()) for part in references.split(",")) if references.strip() else ()
                    if len(levels) > 8 or any(_bounded_number(value, -1e8, 1e8) is None for value in levels):
                        raise ValueError
                except (OverflowError, ValueError):
                    st.warning("Use a valid past entry time with UTC offset and up to eight finite reference levels.")
                else:
                    st.session_state[_POSITION] = (symbol, side, price, entry, horizon, levels)
        if current := st.session_state.get(_POSITION):
            symbol, side, price, entry, horizon, levels = current
            st.text(f"{symbol} · {side} · {horizon}")
            st.text(f"Manual entry: {price if price is not None else 'Not entered'} · {entry or 'Time not entered'}")
            st.text("Manual reference levels: " + (", ".join(map(str, levels)) or "None"))
            if st.button("Clear session position context", key="_hbe_cio_clear_position"):
                st.session_state.pop(_POSITION, None)
                st.rerun()


def render_cio_workspace(gate, universe, *, active_id=None, runtime=None, frames=None, archive_rows=(), on_open=None):
    from .terminal_views import _intro

    _intro("HARMONEXUS · OWNER DESK", "Personal CIO Workspace", "Private analytical context · decision support only")
    if not gate.enabled:
        st.info(gate.notice)
        return
    if gate.store is None:
        if notice := st.session_state.get(_AUTH_MESSAGE):
            st.warning(notice)
        with st.form("_hbe_cio_unlock_form", clear_on_submit=True):
            st.text_input("Local CIO passphrase", key=_PASSWORD_WIDGET, type="password", max_chars=256)
            st.form_submit_button("Unlock private CIO", on_click=_unlock)
        return
    store = gate.store
    st.button("Lock private CIO", key="_hbe_cio_lock", on_click=_clear_owner)
    st.caption("Notes, saves and preferences are visible only in this unlocked local session. Never enter brokerage credentials.")
    instrument_ids = tuple(terminal_registry())
    selected = active_id if active_id in instrument_ids else FLAGSHIP
    pins = owner_priorities(st.session_state.get(PRIORITY_KEY, ()))
    favorites = _symbols(st.session_state.get(FAVORITE_KEY, ()), 25)
    recent = _symbols(st.session_state.get(RECENT_KEY, ()), 5)
    st.subheader("Operator focus")
    st.text("Permanent flagship: XAGUSD · Silver")
    st.text("Temporary priorities: " + (", ".join(pins[1:]) or "None"))
    st.text("Favorites: " + (", ".join(favorites) or "None"))
    st.text("Recently viewed: " + (", ".join(recent) or "None"))
    focus = tuple(dict.fromkeys((*pins, *favorites, *recent)))
    if callable(on_open):
        symbol = st.selectbox("Select a focused workspace", focus, key="_hbe_cio_focus")
        st.button("Open focused instrument", key="_hbe_cio_open", on_click=on_open, args=(symbol,))
    st.caption("Use the terminal directory to change priorities or favorites. Temporary priorities expire after 7 days without changes.")
    st.subheader("Upcoming covered catalysts")
    catalysts = _catalysts(universe, (*pins, selected), runtime, frames)
    if not catalysts:
        st.caption("No qualified upcoming event is attached to the current priority instruments.")
    for event, keys in catalysts:
        st.text(f"{event.date} · {event.clock_et} · {event.label} · {', '.join(dict.fromkeys(keys))}")
    try:
        with st.expander("Personal notes"):
            with st.form("_hbe_cio_note_form", clear_on_submit=True):
                symbol = st.selectbox("Note instrument", instrument_ids, index=instrument_ids.index(selected))
                note = st.text_area("Analytical note", max_chars=1200)
                if st.form_submit_button("Save analytical note"):
                    try:
                        store.save_note(symbol, note)
                    except ValueError as exc:
                        st.warning(str(exc))
                    else:
                        st.success("Private note saved.")
            _render_saved(store, "note")
        with st.expander("Saved research"):
            research = st.selectbox("Approved research reference", tuple(_RESEARCH), format_func=_RESEARCH.__getitem__)
            if st.button("Save research reference", key="_hbe_cio_save_research"):
                store.save_research(research)
                st.success("Research reference saved without copying its underlying dataset.")
            _render_saved(store, "research", on_open)
        with st.expander("Saved intelligence snapshots"):
            options = {}
            candidates = (row for row in archive_rows if isinstance(row, ArchiveRecord) and row.instrument == selected
                          and row.kind is not ArchiveKind.FIXTURE)
            for row in sorted(candidates, key=lambda value: (value.known_at, value.published_at), reverse=True)[:120]:
                options[row.snapshot_id] = (row, f"{row.published_at:%Y-%m-%d %H:%M UTC} · "
                                            f"{row.kind.value} · {row.snapshot_id[:20]}")
            if options:
                identity = st.selectbox("Published snapshot for the active instrument", tuple(options),
                                        format_func=lambda value: options[value][1])
                if st.button("Save derived snapshot", key="_hbe_cio_save_snapshot"):
                    store.save_snapshot(options[identity][0])
                    st.success("The original derived reading and its clock were saved.")
            else:
                st.caption("No qualified archived snapshot is available for the active instrument.")
            _render_saved(store, "snapshot")
    except (OSError, ValueError, sqlite3.Error):
        st.warning("The private workspace could not complete that local storage action.")
    if universe:
        _render_position(tuple(universe), selected)
