"""Explicit operator acquisition. Streamlit only reads the generated publication."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import argparse
import json
import os
import sqlite3

from .acquisition_boc import load_boc_usdcad
from .acquisition_bundesbank import bundesbank_de10y_request, parse_bundesbank_de10y
from .acquisition_catalog import PROVIDERS, REFERENCE_CATALOG
from .acquisition_ecb import ecb_fx_url, parse_ecb_fx_batch
from .acquisition_eia import EIA_CRUDE_URL, parse_eia_crude
from .acquisition_publication import PUBLICATION_PATH, PUBLICATION_SCHEMA, decode_publication, summarize_reference

_ROOT = Path(__file__).resolve().parents[1]
_PRIVATE = _ROOT / ".secrets" / "market-universe"
_URL_HOSTS = frozenset({"www.bankofcanada.ca", "data-api.ecb.europa.eu", "api.statistiken.bundesbank.de", "www.eia.gov"})
_SOURCES = {
    "ECB": ("EURGBP", "EURCHF", "EURAUD"),
    "BOC": ("USDCAD",),
    "BUNDESBANK": ("DE10Y",),
    "EIA": ("USCRUDEFP",),
}
_SQL = """
CREATE TABLE IF NOT EXISTS reading (
    symbol TEXT NOT NULL, day TEXT NOT NULL, value TEXT NOT NULL,
    changed_utc TEXT NOT NULL, PRIMARY KEY (symbol, day)
);
CREATE TABLE IF NOT EXISTS revision (
    symbol TEXT NOT NULL, day TEXT NOT NULL, value TEXT NOT NULL,
    changed_utc TEXT NOT NULL, PRIMARY KEY (symbol, day, changed_utc)
);
CREATE TABLE IF NOT EXISTS source_check (
    provider TEXT PRIMARY KEY, attempted_utc TEXT, successful_utc TEXT, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_lineage (
    symbol TEXT PRIMARY KEY, provider TEXT NOT NULL, series TEXT NOT NULL,
    unit TEXT NOT NULL, frequency TEXT NOT NULL, basis TEXT NOT NULL
);
"""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def read_official(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in _URL_HOSTS or parsed.fragment:
        raise ValueError("Unauthorized market reference endpoint.")
    opener = build_opener(_NoRedirect())
    request = Request(url, headers={"User-Agent": "Harmonexus-MarketReference/1.0", "Accept-Encoding": "identity"})
    with opener.open(request, timeout=20) as response:
        media = response.headers.get_content_type()
        vendor_csv = parsed.netloc == "api.statistiken.bundesbank.de" and media == "application/vnd.bbk.data+csv"
        if not vendor_csv and media not in ("text/html", "text/csv", "application/json", "text/plain", "application/csv"):
            raise ValueError("Unexpected market reference response type.")
        payload = response.read(2_097_153)
        if not 0 < len(payload) <= 2_097_152:
            raise ValueError("Unexpected market reference response size.")
        return payload.decode(response.headers.get_content_charset() or "utf-8-sig")


def _origin(provider, start, end, read):
    if provider == "ECB":
        symbols = _SOURCES["ECB"]
        currencies = tuple(REFERENCE_CATALOG[key].series.split(".")[1] for key in symbols)
        rows = parse_ecb_fx_batch(read(ecb_fx_url(currencies, start=start, end=end)), currencies)
        return {key: rows[currency] for key, currency in zip(symbols, currencies)}
    if provider == "BOC":
        return {"USDCAD": load_boc_usdcad(start, end, read_json=lambda url: json.loads(read(url)))}
    if provider == "BUNDESBANK":
        return {"DE10Y": parse_bundesbank_de10y(read(bundesbank_de10y_request(start, end)))}
    return {"USCRUDEFP": parse_eia_crude(read(EIA_CRUDE_URL))}


def initialize(db: sqlite3.Connection):
    db.executescript(_SQL)


def _iso(now):
    if now.utcoffset() is None:
        raise ValueError("Acquisition requires an explicit UTC-offset clock.")
    return now.astimezone(timezone.utc).isoformat()


def _identity(symbol):
    spec = REFERENCE_CATALOG[symbol]
    return (spec.provider, spec.series, spec.unit, spec.frequency, spec.basis)


def _validate_lineage(db, symbol, *, seed=False):
    identity = _identity(symbol)
    prior = db.execute("SELECT provider, series, unit, frequency, basis FROM source_lineage WHERE symbol=?",
                       (symbol,)).fetchone()
    if prior is None and seed and db.execute("SELECT 1 FROM reading WHERE symbol=? LIMIT 1", (symbol,)).fetchone() is None:
        db.execute("INSERT INTO source_lineage VALUES (?,?,?,?,?,?)", (symbol, *identity))
        return
    if prior != identity:
        raise ValueError("Private series lineage is missing or incompatible with the admitted source.")


def _record(db, symbol, rows, acquired, start, end):
    _validate_lineage(db, symbol, seed=True)
    staged = set()
    for day, value in rows:
        if type(day) is not date or day > end or not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError("Market reference observations did not match the requested scope.")
        if start <= day <= end:
            staged.add((day.isoformat(), value))
    if not staged or len(staged) != len({day for day, value in staged}):
        raise ValueError("Missing or conflicting market reference observations.")
    for day, value in sorted(staged):
        prior = db.execute("SELECT value, changed_utc FROM reading WHERE symbol=? AND day=?", (symbol, day)).fetchone()
        if prior is not None:
            if Decimal(prior[0]) == value:
                continue
            if prior[1] >= acquired:
                raise ValueError("A changed observation arrived out of acquisition order.")
            db.execute("INSERT OR IGNORE INTO revision VALUES (?,?,?,?)", (symbol, day, *prior))
        db.execute("INSERT OR REPLACE INTO reading VALUES (?,?,?,?)", (symbol, day, format(value, "f"), acquired))


def refresh(db: sqlite3.Connection, *, now: datetime, read=read_official, retry_source=None):
    """Batch once per due source; never replace a successful archive with an error."""
    stamp = _iso(now)
    today = now.astimezone(timezone.utc).date()
    outcomes = {}
    for provider, keys in _SOURCES.items():
        if retry_source is not None and provider != retry_source:
            continue
        info = db.execute("SELECT attempted_utc, successful_utc, result FROM source_check WHERE provider=?",
                          (provider,)).fetchone()
        if retry_source is not None and (not info or info[2] != "refresh_failed"):
            outcomes[provider] = "not_failed"
            continue
        policy = PROVIDERS[provider]
        if info and info[0] and retry_source is None:
            delay = policy.delivery_interval_hours if info[2] == "verified" else min(24, policy.delivery_interval_hours)
            if timedelta(0) <= now - datetime.fromisoformat(info[0]) < timedelta(hours=delay):
                outcomes[provider] = "cached" if info[2] == "verified" else "backoff"
                continue
        last_good = info[1] if info else None
        prior = db.execute("SELECT max(day) FROM reading WHERE symbol=?", (keys[0],)).fetchone()[0]
        if prior:
            # Overlap catches recent provider corrections. Monthly EIA is
            # a small static history; use a full window for scheduled revisions.
            start = date.fromisoformat(prior) - timedelta(days=21) if provider != "EIA" else today - timedelta(days=policy.book_depth_years*366)
        else:
            start = today - timedelta(days=policy.book_depth_years*366)
        try:
            records = _origin(provider, start, today, read)
            if set(records) != set(keys):
                raise ValueError("A requested market reference was absent.")
            with db:
                for key in keys:
                    _record(db, key, records[key], stamp, start, today)
                db.execute("INSERT OR REPLACE INTO source_check VALUES (?,?,?,?)", (provider, stamp, stamp, "verified"))
            outcomes[provider] = "verified"
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError, LookupError, ArithmeticError):
            with db:
                db.execute("INSERT OR REPLACE INTO source_check VALUES (?,?,?,?)",
                           (provider, stamp, last_good, "refresh_failed"))
            outcomes[provider] = "refresh_failed"
    return outcomes


def snapshot(db: sqlite3.Connection, *, now: datetime):
    publication = {"schema": PUBLICATION_SCHEMA, "published_at": _iso(now), "instruments": {}}
    for key, spec in REFERENCE_CATALOG.items():
        check = db.execute("SELECT successful_utc, result FROM source_check WHERE provider=?", (spec.provider,)).fetchone()
        if not check or not check[0]:
            continue
        _validate_lineage(db, key)
        rows = [(date.fromisoformat(stamp), Decimal(value)) for stamp, value in db.execute(
            "SELECT day, value FROM reading WHERE symbol=? ORDER BY day", (key,))]
        if len(rows) < (36 if spec.frequency == "monthly" else 120):
            continue
        publication["instruments"][key] = summarize_reference(spec, rows, checked_at=datetime.fromisoformat(check[0]),
                                                              result=check[1])
    decode_publication(publication, now=now)
    return publication


def publish(packet):
    """Atomically export the approved summary only. Never write a partial file."""
    if not packet["instruments"]:
        return False
    decode_publication(packet, now=datetime.now(timezone.utc))
    try:
        previous = json.loads(PUBLICATION_PATH.read_text(encoding="utf-8"))
        decode_publication(previous, now=datetime.now(timezone.utc))
        if previous["instruments"] == packet["instruments"]:
            return True
    except (OSError, ValueError, TypeError, UnicodeError):
        pass
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=PUBLICATION_PATH.parent,
                                prefix=".reference-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(packet, handle, ensure_ascii=True, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(temporary, PUBLICATION_PATH)
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Refresh due public sources and publish a bounded summary.")
    parser.add_argument("--check", action="store_true", help="Validate and list the current public summary without network.")
    parser.add_argument("--retry-source", choices=tuple(_SOURCES),
                        help="Retry just a failed source once, after a verified endpoint or parser correction.")
    args = parser.parse_args()
    if args.refresh == args.check:
        parser.error("choose exactly one: --refresh or --check")
    if args.retry_source and not args.refresh:
        parser.error("--retry-source requires --refresh")
    now = datetime.now(timezone.utc)
    if args.refresh:
        if not _PRIVATE.resolve().is_relative_to(_ROOT / ".secrets"):
            raise SystemExit("Private archive path is outside the ignored directory.")
        _PRIVATE.mkdir(parents=True, exist_ok=True)
        archive = _PRIVATE / "references.sqlite3"
        lock = _PRIVATE / "refresh.lock"
        if not archive.resolve().is_relative_to(_PRIVATE.resolve()):
            raise SystemExit("Private archive is outside the ignored directory.")
        try:
            lock.touch(exist_ok=False)
        except FileExistsError:
            raise SystemExit("A reference refresh owns the local lock; no request was sent.") from None
        try:
            with sqlite3.connect(archive) as db:
                initialize(db)
                states = refresh(db, now=now, retry_source=args.retry_source)
                print("Sources: " + " · ".join(f"{name}={state}" for name, state in states.items()))
                try:
                    packet = snapshot(db, now=now)
                except (ArithmeticError, ValueError):
                    raise SystemExit("Private series validation failed; the public reference summary was not changed.") from None
                if not publish(packet):
                    raise SystemExit("No new qualified reference publication; existing summary was left unchanged.")
        finally:
            lock.unlink()
    try:
        packet = json.loads(PUBLICATION_PATH.read_text(encoding="utf-8"))
        admitted = decode_publication(packet, now=now)
    except (OSError, TypeError, ValueError, UnicodeError):
        raise SystemExit("The public reference summary is missing or invalid.") from None
    for name, row in admitted.items():
        print(f"{name:11} {row.instrument.provider:10} {row.first_on}..{row.last_on}  "
              f"n={row.observations:<5} {row.status(now)}")
    return 0 if not args.refresh or not any(s in ("refresh_failed", "backoff") for s in states.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
