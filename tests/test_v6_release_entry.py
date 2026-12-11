from pathlib import Path
import sys

from streamlit.testing.v1 import AppTest

from hbe_v6 import terminal_source
from hbe_v6.release_entry import RELEASE_VERSION, use_v6
from hbe_v6.terminal_navigation import DESTINATIONS

_ROOT = Path(__file__).resolve().parents[1]


def test_canonical_v6_routes_are_opt_in_and_rollback_wins():
    assert not use_v6({})
    assert all(use_v6({"view": route}) for route in DESTINATIONS)
    assert not use_v6({"view": "instrument", "terminal": "legacy"})
    assert not use_v6({"view": "instrument"}, disabled=True)
    assert not use_v6({"view": ["instrument"]})
    assert use_v6({"terminal": "v6"})


def test_hosted_app_ignores_private_and_fixture_launch_flags(monkeypatch):
    monkeypatch.setattr(terminal_source, "_configured_connection", lambda: None)
    monkeypatch.setenv("HBE_CIO_PASSWORD", "Synthetic-test-passphrase-only")
    monkeypatch.setattr(sys, "argv", ["app.py", "--fixture", "--private-cio", "--private-silver-history=unused"])
    app = AppTest.from_file(str(_ROOT / "app.py"))
    app.query_params.update(view="cio", instrument="XAGUSD")
    app = app.run()
    assert not app.exception
    html = " ".join(node.proto.body for node in app.get("html"))
    assert f"V{RELEASE_VERSION}" in html and "Personal CIO Workspace" in html
    assert "LOCAL PREVIEW · SYNTHETIC" not in html
    assert not any("passphrase" in field.label.lower() for field in app.text_input)
    assert any("Private CIO is disabled" in info.value for info in app.info)
    app.radio(key="hbe_active_view").set_value("command").run()
    assert not app.exception
