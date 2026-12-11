"""Offline release acceptance for the Harmonexus V6 terminal.

The Streamlit driver renders in-process using explicit fixtures and stubbed
workbook boundaries. No provider, credential, scheduler, archive write or
production URL is required. The JSON output is deliberately free of exception
text, rendered payloads, host paths and environment values.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from html import escape
from io import StringIO
import json
import logging
from math import ceil, isfinite
from pathlib import Path
import platform
import socket
from statistics import median
import sys
from time import perf_counter
from unittest.mock import patch


_REPO = Path(__file__).resolve().parents[1]
_ENTRY = _REPO / "v6_terminal.py"
_SCORED = (
    "XAGUSD", "GOLD", "COPPER", "PLATINUM", "US30", "SPX500", "NAS100", "RUSSELL2000", "DXY",
    "EURUSD", "GBPUSD", "GBPJPY", "EURJPY", "USDJPY", "USDDKK", "US2Y", "US5Y", "US10Y", "US30Y",
)
_REFERENCES = ("EURGBP", "EURCHF", "EURAUD", "USDCAD", "DE10Y", "USCRUDEFP")
_DESKS = ("command", "radar", "compare", "archive", "cio", "observatory")
_APPTEST_TIMEOUT_SECONDS = 10
_FAULT_SENTINEL = "local-release-test-private-marker"


def _positive(value):
    result = float(value)
    if not isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("Enter a finite positive number of milliseconds.")
    return result


def _memory():
    """Current working set and peak in MiB where the host exposes them."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            process = ctypes.windll.kernel32.GetCurrentProcess
            process.restype = wintypes.HANDLE
            get_info = ctypes.windll.psapi.GetProcessMemoryInfo
            get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD)
            get_info.restype = wintypes.BOOL
            counters = _Counters()
            counters.cb = ctypes.sizeof(counters)
            if get_info(process(), ctypes.byref(counters), counters.cb):
                return {"current_mib": round(counters.WorkingSetSize / 1048576, 1),
                        "peak_mib": round(counters.PeakWorkingSetSize / 1048576, 1)}
        if sys.platform.startswith("linux"):
            values = {}
            with Path("/proc/self/status").open(encoding="ascii") as status:
                for line in status:
                    key, _, value = line.partition(":")
                    if key in ("VmRSS", "VmHWM"):
                        values[key] = int(value.split()[0]) / 1024
            if values:
                return {"current_mib": round(values["VmRSS"], 1), "peak_mib": round(values["VmHWM"], 1)}
        if sys.platform == "darwin":
            import resource

            return {"current_mib": None,
                    "peak_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576, 1)}
    except (OSError, ValueError, KeyError, AttributeError, ImportError):
        pass
    return {"current_mib": None, "peak_mib": None}


def _latencies(samples):
    if not samples:
        return {"samples": 0, "median_ms": None, "p95_ms": None, "max_ms": None}
    order = sorted(samples)
    return {"samples": len(order), "median_ms": round(median(order), 1),
            "p95_ms": round(order[ceil(.95 * len(order)) - 1], 1), "max_ms": round(order[-1], 1)}


def _synthetic_rows():
    published = datetime(2026, 12, 11, 20, 0, 0, 12000, tzinfo=timezone.utc)
    rows = tuple({
        "As Of": published.isoformat(), "Instrument": key,
        "Direction": ("Bullish", "Bearish", "Neutral")[index % 3],
        "Strength": 2 + index % 7 / 2, "Directional Score": (index - 7) / 4,
        "Confidence": 58 + index, "Regime Age (Trading Days)": index + 1, "Evidence Status": "STRONG",
    } for index, key in enumerate(_SCORED))
    return published, rows


def _score_parity(rows, published):
    from directional_display import signed_bias
    from hbe_v6.contracts import EvidenceStatus
    from hbe_v6.snapshot import build_snapshot

    before = tuple(dict(row) for row in rows)
    snapshot = build_snapshot(rows, now=published + timedelta(minutes=1), source_mode="live")
    if set(snapshot) != set(_SCORED) or before != rows:
        return False
    for row in rows:
        item = snapshot[row["Instrument"]]
        evidence = item.evidence["directional_score"]
        if (evidence.status is not EvidenceStatus.MODELED or evidence.published_at != published
                or evidence.value.get("calibrated_strength") != row["Strength"]
                or evidence.value.get("normalized_directional") != row["Directional Score"]
                or evidence.value.get("signed_calibrated") != signed_bias(row["Direction"], row["Strength"])
                or item.evidence["direction"].value != row["Direction"]
                or item.evidence["confidence"].value != row["Confidence"]
                or item.evidence["price_observation"].value is not None):
            return False
    return True


def _html(app):
    return "\n".join(node.proto.body for node in app.get("html"))


def _uncaught(app):
    return bool(app.exception)


def _verify(args):
    import streamlit
    from streamlit.testing.v1 import AppTest
    from hbe_v6 import acquisition_publication, terminal_source as source
    from hbe_v6.registry import load_registry
    from hbe_v6.terminal_instrument import WORKSPACE_TABS
    from hbe_v6.terminal_navigation import DESTINATIONS, INSTRUMENT_KEY, NAV_KEY

    refs = acquisition_publication.load_market_references()
    registry = load_registry()
    failed = []
    expected_routes = {}
    direct = []
    navigation = []
    checks = {}
    network_attempts = 0

    def check(label, result):
        checks[label] = bool(result)
        if not result:
            failed.append(label)

    def forbid_external(*_args, **_kwargs):
        nonlocal network_attempts
        network_attempts += 1
        raise RuntimeError("External access disabled for release acceptance.")

    def app_for(route, symbol, fixture="base"):
        view = AppTest.from_file(str(_ENTRY), default_timeout=_APPTEST_TIMEOUT_SECONDS)
        view.query_params.update(view=route, instrument=symbol)
        with patch.object(source, "requested_fixture", return_value=fixture):
            return view.run()

    def guarded(label, run):
        try:
            return run()
        except Exception:
            failed.append(label)
            return None

    def render_desk(route):
        app = app_for(route, "XAGUSD")
        content = _html(app)
        check(f"desk:{route}", not _uncaught(app) and escape(DESTINATIONS[route]) in content
              and "LOCAL PREVIEW · SYNTHETIC" in content)
        if route == "cio":
            check("owner_cio_locked_off_in_standard_preview",
                  not any("passphrase" in item.label.lower() for item in app.text_input)
                  and not any("retain current workbook" in item.label.lower() for item in app.button))
        return app

    mem_before = _memory()
    with patch.object(sys, "argv", [str(_ENTRY)]), patch.object(socket.socket, "connect", forbid_external), \
            patch.object(socket.socket, "connect_ex", forbid_external), patch.object(socket, "getaddrinfo", forbid_external), \
            patch.object(source, "_configured_connection", return_value=None), \
            patch.object(source, "read_live_frames", side_effect=forbid_external):
        clock = perf_counter()
        first_app = guarded("desk:command:exception", lambda: render_desk("command"))
        cold_ms = round((perf_counter() - clock) * 1000, 1)
        check("registry_slices", set(registry) == set(_SCORED) and set(refs) == set(_REFERENCES)
              and not (registry.keys() & refs.keys()))
        published, scores = _synthetic_rows()
        check("all_19_score_projections_match_canonical_display", _score_parity(scores, published))
        for symbol in (*_SCORED, *_REFERENCES):
            started = perf_counter()
            app = guarded(f"instrument:{symbol}:exception", lambda: app_for("instrument", symbol))
            direct.append((perf_counter() - started) * 1000)
            ok = False
            if app is not None and not _uncaught(app):
                content = _html(app)
                has_download = bool(app.get("download_button"))
                if symbol in _SCORED:
                    identity = registry.get(symbol)
                    ok = bool(identity and f'id="hx-instrument-title">{escape(identity.name)}</h1>' in content
                              and tuple(tab.label for tab in app.tabs[:len(WORKSPACE_TABS)]) == WORKSPACE_TABS
                              and has_download)
                elif symbol in refs:
                    ok = (escape(refs[symbol].instrument.name) in content and bool(app.get("plotly_chart"))
                          and any("No calibrated direction" in info.value for info in app.info) and has_download)
                ok = ok and app.session_state[INSTRUMENT_KEY] == symbol and app.session_state[NAV_KEY] == "instrument"
            expected_routes[symbol] = ok
            check(f"instrument:{symbol}", ok)
        for route in _DESKS[1:]:
            guarded(f"desk:{route}:exception", lambda: render_desk(route))
        if first_app is not None and not _uncaught(first_app):
            for _ in range(args.navigation_repeats):
                for route in ("radar", "compare", "archive", "command"):
                    started = perf_counter()

                    def navigate():
                        with patch.object(source, "requested_fixture", return_value="base"):
                            return first_app.radio(key=NAV_KEY).set_value(route).run()

                    first_app = guarded(f"navigation:{route}:exception", navigate)
                    navigation.append((perf_counter() - started) * 1000)
                    if not first_app or _uncaught(first_app) or first_app.session_state[NAV_KEY] != route:
                        failed.append(f"navigation:{route}")
                        break
                if not first_app:
                    break

        for fixture, label in (("stale", "Silver observation stale"), ("failure", "Silver observation unavailable"),
                               ("empty", "No published snapshot")):
            app = guarded(f"fixture:{fixture}:exception", lambda: app_for("instrument", "XAGUSD", fixture))
            check(f"fixture:{fixture}", bool(app and not _uncaught(app) and label in _html(app)
                  and "LOCAL PREVIEW · SYNTHETIC" in _html(app)))

        app = guarded("missing_credentials:exception", lambda: app_for("instrument", "XAGUSD", None))
        check("missing_credentials", bool(app and not _uncaught(app) and "Source not configured" in _html(app)
              and "LOCAL PREVIEW" not in _html(app)))

        with patch.object(source, "_configured_connection", return_value=("local-stub", {})), \
                patch.object(source, "read_live_frames", side_effect=RuntimeError(_FAULT_SENTINEL)):
            app = guarded("provider_failure:exception", lambda: app_for("instrument", "XAGUSD", None))
            check("provider_failure", bool(app and not _uncaught(app) and "Provider read failed" in _html(app)
                  and "LOCAL PREVIEW" not in _html(app) and _FAULT_SENTINEL not in _html(app)))

        from hbe_v6.contracts import EvidenceStatus
        from hbe_v6.snapshot import build_snapshot

        malformed = build_snapshot(scores, now=published + timedelta(minutes=1), source_mode="live",
                                   runtime_rows=({"Runtime ID": "HEL-035:test", "Chunk Index": 1, "Chunk Count": 1,
                                                  "Payload Chunk": _FAULT_SENTINEL},))
        price = malformed["XAGUSD"].evidence["price_observation"]
        check("malformed_runtime_withholds_price_preserves_score",
              price.status is EvidenceStatus.UNAVAILABLE and price.value is None
              and malformed["XAGUSD"].evidence["directional_score"].status is EvidenceStatus.MODELED
              and _FAULT_SENTINEL not in str(price.to_dict()))
        with patch.object(acquisition_publication, "_read_packaged", return_value={}):
            app = guarded("missing_reference_publication:exception", lambda: app_for("instrument", "USDCAD"))
            check("missing_reference_publication_falls_back_safely", bool(
                app and not _uncaught(app) and app.session_state[INSTRUMENT_KEY] == "XAGUSD"
                and "Instrument link not recognized" in _html(app)
                and "Download reference briefing" not in _html(app)))

        check("no_external_network_or_workbook_requests", network_attempts == 0)

    nav = _latencies(navigation)
    if args.max_startup_ms is not None:
        check("startup_budget", cold_ms <= args.max_startup_ms)
    if args.max_navigation_p95_ms is not None:
        check("navigation_budget", nav["p95_ms"] is not None and nav["p95_ms"] <= args.max_navigation_p95_ms)
    return {
        "status": "PASS" if not failed else "FAIL", "mode": "local isolated Streamlit AppTest",
        "run": {"entry": _ENTRY.name, "platform": sys.platform, "python": platform.python_version(),
                "streamlit": streamlit.__version__, "navigation_repeats": args.navigation_repeats,
                "startup_budget_ms": args.max_startup_ms, "navigation_p95_budget_ms": args.max_navigation_p95_ms},
        "workspaces": {"scored_verified": sum(expected_routes.get(key, False) for key in _SCORED),
                       "reference_verified": sum(expected_routes.get(key, False) for key in _REFERENCES)},
        "checks": checks, "failed_checks": list(dict.fromkeys(failed)),
        "timings": {"first_fixture_render_ms": cold_ms, "direct_instrument_routes": _latencies(direct),
                    "in_session_navigation": nav,
                    "scope": "Server-side AppTest only; not browser/device, network, or Cloud production latency."},
        "process_memory_mib": {"before": mem_before, "after": _memory(),
                               "scope": "AppTest Python process working set/peak, not browser or deployed server."},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--navigation-repeats", type=int, choices=range(1, 6), default=2, metavar="1..5")
    parser.add_argument("--max-startup-ms", type=_positive, help="Optional budget for first fixture render.")
    parser.add_argument("--max-navigation-p95-ms", type=_positive, help="Optional budget for fixture navigation p95.")
    args = parser.parse_args()
    sys.path.insert(0, str(_REPO))
    sys.dont_write_bytecode = True
    logging.disable(logging.CRITICAL)
    # Application errors can include tracebacks or provider inputs. Never
    # output runner streams; report only predetermined assertion labels.
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        try:
            report = _verify(args)
        except Exception:
            report = {"status": "FAIL", "mode": "local isolated Streamlit AppTest",
                      "failed_checks": ["acceptance_harness_initialization"]}
    print(json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
