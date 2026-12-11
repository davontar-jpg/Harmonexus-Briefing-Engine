"""Privacy, authorization and local retention for the Character 07 CIO desk."""
from collections import deque
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from hbe_v6 import cio_workspace as cio
from hbe_v6.archive_intelligence import ArchiveKind, build_archive
from hbe_v6.terminal_navigation import FAVORITE_KEY, PRIORITY_KEY, RECENT_KEY

NOW = datetime(2026, 12, 11, 19, tzinfo=timezone.utc)
TEST_PASSPHRASE = "synthetic-test-phrase-123"


@pytest.mark.parametrize("headers", [
    {},
    {"Host": "harmonexus.streamlit.app"},
    {"Host": "127.0.0.1:8765", "Origin": "https://outside.example"},
    {"Host": "127.0.0.1:8765", "Forwarded": 'for=198.51.100.1'},
    {"Host": "127.0.0.1:8765", "X-Forwarded-Host": "127.0.0.1:8765"},
    {"Host": "127.0.0.1:8765", "sec-fetch-site": "cross-site"},
    {"Host": "127.0.0.1:99999"},
])
def test_untrusted_request_is_rejected(headers):
    assert not cio._local_request(headers)


@pytest.mark.parametrize("headers", [
    {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"},
    {"Host": "[::1]:8765", "Origin": "http://[::1]:8765"},
    {"Host": "localhost:8765"},
])
def test_normal_local_host_passes_header_validation(headers):
    assert cio._local_request(headers)


def test_gate_requires_opt_in_exact_bind_passphrase_and_authenticated_session(monkeypatch, tmp_path):
    store_path = tmp_path/"cio.sqlite3"
    monkeypatch.setattr(cio, "_DB", store_path)
    fake_st = SimpleNamespace(session_state={}, context=SimpleNamespace(headers={"Host": "127.0.0.1:8765"}))
    monkeypatch.setattr(cio, "st", fake_st)
    monkeypatch.setattr(cio, "_owner_lease_watch", lambda: None)
    monkeypatch.setattr(cio, "_FAILURES", deque())
    monkeypatch.setenv(cio.OWNER_PASSWORD_ENV, TEST_PASSPHRASE)
    assert cio.owner_gate([], "127.0.0.1").store is None
    assert not cio.owner_gate([cio.OWNER_FLAG], "localhost").enabled
    assert not cio.owner_gate([cio.OWNER_FLAG], "0.0.0.0").enabled
    assert not cio.owner_gate([cio.OWNER_FLAG], "127.0.0.1", fixture=True).enabled
    pending = cio.owner_gate([cio.OWNER_FLAG], "127.0.0.1")
    assert pending.enabled and not pending.store and not store_path.exists()
    fake_st.session_state[cio._PASSWORD_WIDGET] = TEST_PASSPHRASE
    cio._unlock()
    assert fake_st.session_state[cio._PASSWORD_WIDGET] == ""
    assert TEST_PASSPHRASE not in str(fake_st.session_state)
    assert isinstance(cio.owner_gate([cio.OWNER_FLAG], "127.0.0.1").store, cio.OwnerStore)
    assert not store_path.exists(), "Authenticating alone does not write the private DB"
    fake_st.session_state.update({cio._HYDRATED: True, FAVORITE_KEY: ("GOLD",), cio._POSITION: ("GOLD", "Long")})
    monkeypatch.setenv(cio.OWNER_PASSWORD_ENV, "new-synthetic-test-phrase-456")
    assert cio.owner_gate([cio.OWNER_FLAG], "127.0.0.1").store is None
    assert fake_st.session_state[FAVORITE_KEY] == ()
    assert cio._POSITION not in fake_st.session_state


def test_unlock_budget_is_shared_and_expiring(monkeypatch):
    monkeypatch.setenv(cio.OWNER_PASSWORD_ENV, TEST_PASSPHRASE)
    monkeypatch.setattr(cio, "_FAILURES", deque())
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(cio, "st", fake_st)
    timestamp = {"now": 100.0}
    monkeypatch.setattr(cio, "monotonic", lambda: timestamp["now"])
    for _ in range(5):
        fake_st.session_state = {cio._PASSWORD_WIDGET: "wrong-test-passphrase"}
        cio._unlock()
        assert cio._AUTH not in fake_st.session_state
    fake_st.session_state = {cio._PASSWORD_WIDGET: TEST_PASSPHRASE}
    cio._unlock()
    assert cio._AUTH not in fake_st.session_state
    assert "rate limited" in fake_st.session_state[cio._AUTH_MESSAGE]
    timestamp["now"] += 301
    fake_st.session_state[cio._PASSWORD_WIDGET] = TEST_PASSPHRASE
    cio._unlock()
    assert cio._AUTH in fake_st.session_state


def test_preferences_restore_across_store_instances_and_expire_without_extending_on_reads(tmp_path):
    path = tmp_path/"owner.sqlite3"
    saved = cio.OwnerStore(path)
    cues = {FAVORITE_KEY: ("GOLD", "GOLD", "unregistered"),
            PRIORITY_KEY: ["XAGUSD", "GOLD", "DE10Y"], RECENT_KEY: ("US30", "XAGUSD")}
    saved.save_preferences(cues, now=NOW)
    new_session = cio.OwnerStore(path)
    assert new_session.preferences(now=NOW) == {
        FAVORITE_KEY: ("GOLD",), PRIORITY_KEY: ("GOLD", "DE10Y"), RECENT_KEY: ("US30", "XAGUSD")}
    new_session.save_preferences(cues, now=NOW+timedelta(days=6))
    assert PRIORITY_KEY not in new_session.preferences(now=NOW+timedelta(days=8))
    assert RECENT_KEY not in new_session.preferences(now=NOW+timedelta(days=46))
    assert new_session.preferences(now=NOW+timedelta(days=46))[FAVORITE_KEY] == ("GOLD",)


def _row(**changes):
    index = build_archive([{
        "Instrument": "XAGUSD", "As Of": (NOW-timedelta(minutes=10)).isoformat(), "Direction": "Bullish",
        "Regime": "Bullish", "Strength": 6.4, "Confidence": 65.0, "raw_private": "NEVER_COPY_THIS",
    }], as_of=NOW)
    return replace(index.records[0], **changes)


def test_saves_frozen_derived_snapshots_not_raw_payloads_and_ignores_duplicate_id(tmp_path):
    path = tmp_path/"owner.sqlite3"
    store = cio.OwnerStore(path)
    store.save_snapshot(_row(), now=NOW)
    store.save_snapshot(_row(direction="Bearish", signed_conviction=-6.4), now=NOW+timedelta(minutes=1))
    [[key, _, body]] = cio.OwnerStore(path).items("snapshot", now=NOW+timedelta(minutes=2))
    assert key == body["snapshot_id"] == _row().snapshot_id
    assert body["direction"] == "Bullish"
    assert "raw_private" not in body and b"NEVER_COPY_THIS" not in path.read_bytes()
    for row in (_row(kind=ArchiveKind.FIXTURE), _row(known_at=NOW+timedelta(minutes=2)),
                _row(snapshot_id="C:\\secret.json")):
        with pytest.raises(ValueError):
            store.save_snapshot(row, now=NOW)


def test_notes_and_research_are_isolated_bounded_and_expire(tmp_path, monkeypatch):
    monkeypatch.setenv(cio.OWNER_PASSWORD_ENV, TEST_PASSPHRASE)
    path = tmp_path/"owner.sqlite3"
    store = cio.OwnerStore(path)
    with pytest.raises(ValueError):
        store.save_note("XAGUSD", f"This is the password={TEST_PASSPHRASE}", now=NOW)
    with pytest.raises(ValueError):
        store.save_research("C:\\some-private-archive.txt", now=NOW)
    assert not path.exists()
    note_id = store.save_note("XAGUSD", "Observation. Not an executable recommendation.", now=NOW)
    store.save_research("silver-trends", now=NOW)
    saved = store.items("note", now=NOW)
    assert saved[0][0] == note_id
    assert store.items("research", now=NOW+timedelta(days=400))
    assert not store.items("note", now=NOW+timedelta(days=366))
    assert not store.items("research", now=NOW+timedelta(days=731))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM saved_item").fetchone() == (0,)
    assert TEST_PASSPHRASE.encode() not in path.read_bytes()


def test_unconfigured_public_cio_route_has_no_private_widgets():
    app = AppTest.from_string("""
from hbe_v6.cio_workspace import owner_gate, render_cio_workspace
render_cio_workspace(owner_gate([], None), {})
""").run()
    assert not app.exception
    assert any("disabled" in row.value for row in app.info)
    assert not app.text_area and not app.text_input and not app.button


def test_cio_app_unlock_is_session_private_and_lock_hides_saved_data(tmp_path, monkeypatch):
    monkeypatch.setenv(cio.OWNER_PASSWORD_ENV, TEST_PASSPHRASE)
    monkeypatch.setattr(cio, "_FAILURES", deque())
    monkeypatch.setattr(cio, "_local_request", lambda headers: True)  # AppTest has no browser Host header
    store = cio.OwnerStore(tmp_path/"isolated.sqlite3")
    monkeypatch.setattr(cio, "OwnerStore", lambda: store)
    note = "Private synthetic note for exactly one unlocked session."
    store.save_note("XAGUSD", note)
    script = """
from hbe_v6.cio_workspace import OWNER_FLAG, owner_gate, render_cio_workspace, hydrate_owner_preferences
gate = owner_gate([OWNER_FLAG], "127.0.0.1")
hydrate_owner_preferences(gate.store)
render_cio_workspace(gate, {})
"""
    app = AppTest.from_string(script).run()
    assert not app.exception and not app.text
    assert app.text_input[0].label == "Local CIO passphrase"
    app.text_input[0].set_value(TEST_PASSPHRASE).run()
    next(widget for widget in app.button if widget.label == "Unlock private CIO").click().run()
    assert not app.exception and any(row.value == note for row in app.text)
    assert TEST_PASSPHRASE not in str(app.session_state)
    other = AppTest.from_string(script).run()
    assert not other.exception and not other.text and other.text_input[0].label == "Local CIO passphrase"
    app.button(key="_hbe_cio_lock").click().run()
    assert not app.exception and not app.text and app.text_input[0].label == "Local CIO passphrase"
def test_malformed_saved_note_is_withheld_while_valid_notes_survive(tmp_path):
    store = cio.OwnerStore(tmp_path / "workspace.sqlite3")
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    valid = store.save_note("XAGUSD", "Valid private thesis note", now=now)
    with store._database() as db:
        db.execute("INSERT INTO saved_item VALUES (?,?,?,?)", ("note", "a"*24, now.isoformat(), "{}"))
    assert [row[0] for row in store.items("note", now=now)] == [valid]
