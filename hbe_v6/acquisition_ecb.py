"""ECB EXR daily reference rates; quote currency units per one euro.

Use only official EXR reference observations, never broker/spot replacements.
API: https://data.ecb.europa.eu/help/api/data
Methodology: https://data.ecb.europa.eu/methodology/exchange-rates
Attribution: Source: ECB statistics.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from urllib.parse import urlencode
import csv
import io
import re


ECB_INSTRUMENTS = MappingProxyType({"EURGBP": "GBP", "EURCHF": "CHF", "EURAUD": "AUD"})
ECB_ATTRIBUTION = "Source: ECB statistics"
ECB_API_ROOT = "https://data-api.ecb.europa.eu/service/data/EXR"
ECB_MAX_CSV_BYTES = 2 * 1024 * 1024
_MAX_OBSERVATIONS = 2600
_MAX_DAYS = 3660
_FIELDS = frozenset({"KEY", "FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX", "TIME_PERIOD", "OBS_VALUE"})
_PRICE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _currency_codes(currencies: str | Iterable[str]) -> tuple[str, ...]:
    if isinstance(currencies, str):
        currencies = (currencies,)
    codes = set()
    for code in currencies:
        if not isinstance(code, str) or code not in ECB_INSTRUMENTS.values():
            raise ValueError("ECB currency is outside the verified reference-rate scope.")
        codes.add(code)
    if not codes:
        raise ValueError("Select at least one verified ECB reference rate.")
    return tuple(sorted(codes))


def ecb_fx_url(
    currencies: str | Iterable[str], *, start: date | None = None, end: date | None = None,
    observations: int | None = None,
) -> str:
    """Build a bounded batch GET; default to a recent overlap for revisions."""
    key = f"D.{'+'.join(_currency_codes(currencies))}.EUR.SP00.A"
    query = {"format": "csvdata", "detail": "dataonly"}
    if start is not None or end is not None:
        if (
            type(start) is not date or type(end) is not date
            or not 0 <= (end - start).days <= _MAX_DAYS or observations is not None
        ):
            raise ValueError("ECB date windows require ordered dates and at most 3,660 days.")
        query.update(startPeriod=start.isoformat(), endPeriod=end.isoformat())
    else:
        count = 120 if observations is None else observations
        if type(count) is not int or not 1 <= count <= _MAX_OBSERVATIONS:
            raise ValueError("ECB observation count is outside the bounded request range.")
        query["lastNObservations"] = str(count)
    return f"{ECB_API_ROOT}/{key}?{urlencode(query)}"


def parse_ecb_fx_batch(
    text: str, currencies: str | Iterable[str],
) -> dict[str, tuple[tuple[date, Decimal], ...]]:
    """Validate unit, daily series identity and dates. Omit gaps, reject conflicts."""
    expected = _currency_codes(currencies)
    if not isinstance(text, str) or not text or len(text) > ECB_MAX_CSV_BYTES:
        raise ValueError("ECB CSV is missing or outside the supported payload size.")
    if len(text.encode("utf-8")) > ECB_MAX_CSV_BYTES:
        raise ValueError("ECB CSV is outside the supported payload size.")
    quotes: dict[str, dict[date, Decimal]] = {code: {} for code in expected}
    try:
        reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
        fields = next(reader, ())
        if len(fields) != len(set(fields)) or not _FIELDS.issubset(fields):
            raise ValueError("Unexpected ECB reference-rate CSV header.")
        positions = {name: fields.index(name) for name in _FIELDS}
        for index, row in enumerate(reader):
            if index >= _MAX_OBSERVATIONS * len(expected):
                raise ValueError("ECB CSV contains more rows than a supported request.")
            if not row:
                continue
            if len(row) != len(fields):
                raise ValueError("ECB reference-rate CSV row does not match its header.")
            get = lambda name: row[positions[name]]
            currency = get("CURRENCY")
            if (
                currency not in quotes
                or get("KEY") != f"EXR.D.{currency}.EUR.SP00.A"
                or (get("FREQ"), get("CURRENCY_DENOM"), get("EXR_TYPE"), get("EXR_SUFFIX"))
                != ("D", "EUR", "SP00", "A")
            ):
                raise ValueError("ECB response contains an unrequested or incompatible series.")
            period = get("TIME_PERIOD")
            if _DATE.fullmatch(period) is None:
                raise ValueError("ECB reference observation has an invalid day.")
            day = date.fromisoformat(period)
            if day.weekday() >= 5:
                raise ValueError("ECB reference observation is not on a working day.")
            value = get("OBS_VALUE")
            if not value:
                continue
            if _PRICE.fullmatch(value) is None:
                raise ValueError("ECB reference observation is not a plain decimal number.")
            number = Decimal(value)
            if not Decimal(0) < number <= Decimal(1_000_000):
                raise ValueError("ECB reference observation is outside the supported value bounds.")
            previous = quotes[currency].setdefault(day, number)
            if number != previous:
                raise ValueError("ECB reference-rate CSV has conflicting observations for one day.")
    except csv.Error as error:
        raise ValueError("Malformed ECB reference-rate CSV.") from error
    return {code: tuple(sorted(rows.items())) for code, rows in quotes.items()}


def parse_ecb_fx(text: str, currency: str) -> tuple[tuple[date, Decimal], ...]:
    """Parse a single requested ECB currency, quoted against EUR."""
    return parse_ecb_fx_batch(text, currency)[currency]
