"""Bank of Canada Valet reference rates; published aggregates, not trade prices."""

from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
import re
from urllib.parse import urlencode


BOC_USDCAD_SERIES = "FXUSDCAD"
BOC_USDCAD_URL = "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json"
BOC_TERMS_URL = "https://www.bankofcanada.ca/terms/"
BOC_METHODOLOGY_URL = "https://www.bankofcanada.ca/rates/exchange/background-information-on-foreign-exchange-rates/"
BOC_USDCAD_UNIT = "Canadian dollars per US dollar"
BOC_USDCAD_FIRST_DATE = date(2017, 3, 1)
BOC_TIMEZONE = "America/Toronto"
BOC_EXPECTED_PUBLICATION_LOCAL = "16:30"
_MAX_WINDOW_DAYS = 3660
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
_VALUE = re.compile(r"[0-9]{1,4}(\.[0-9]{1,8})?", re.ASCII)
_MISSING = ("", "NA", "N/A", "Not available", None)


def boc_usdcad_request_url(start: date, end: date) -> str:
    """Construct a bounded request over the current daily-average methodology."""
    if (type(start) is not date or type(end) is not date or start < BOC_USDCAD_FIRST_DATE
            or not 0 <= (end - start).days <= _MAX_WINDOW_DAYS):
        raise ValueError("Bank of Canada USD/CAD date window is not supported.")
    return BOC_USDCAD_URL + "?" + urlencode({"start_date": start.isoformat(), "end_date": end.isoformat()})


def parse_boc_usdcad(payload: object) -> tuple[tuple[date, Decimal], ...]:
    """Validate original denomination, reject conflicting dates, and preserve exact values."""
    if not isinstance(payload, Mapping):
        raise ValueError("Invalid Bank of Canada Valet JSON response.")
    series = payload.get("seriesDetail")
    entry = series.get(BOC_USDCAD_SERIES) if isinstance(series, Mapping) else None
    metadata = entry.get("metadata") if isinstance(entry, Mapping) else None
    if (not isinstance(metadata, Mapping) or metadata.get("unit") != BOC_USDCAD_UNIT
            or metadata.get("frequency") != "Business daily" or entry.get("dateFormat") != "daily"):
        raise ValueError("Bank of Canada USD/CAD series identity or denomination is unverified.")
    observations = payload.get("observations")
    if not isinstance(observations, list) or len(observations) > _MAX_WINDOW_DAYS + 1:
        raise ValueError("Invalid Bank of Canada USD/CAD observation envelope.")

    values: dict[date, Decimal] = {}
    for row in observations:
        raw_date = row.get("d") if isinstance(row, Mapping) else None
        if not isinstance(raw_date, str) or not _DATE.fullmatch(raw_date):
            raise ValueError("Invalid Bank of Canada USD/CAD publication date.")
        try:
            day = date.fromisoformat(raw_date)
        except ValueError:
            raise ValueError("Invalid Bank of Canada USD/CAD publication date.") from None
        cell = row.get(BOC_USDCAD_SERIES, {})
        if not isinstance(cell, Mapping):
            raise ValueError("Invalid Bank of Canada USD/CAD value envelope.")
        raw_value = cell.get("v")
        if raw_value in _MISSING:
            continue  # A blank publication is not an observed value.
        if day < BOC_USDCAD_FIRST_DATE or day.weekday() >= 5:
            raise ValueError("Unexpected Bank of Canada USD/CAD reference date.")
        if not isinstance(raw_value, str) or not _VALUE.fullmatch(raw_value) or Decimal(raw_value) <= 0:
            raise ValueError("Invalid Bank of Canada USD/CAD indicative rate.")
        value = Decimal(raw_value)
        if day in values and values[day] != value:
            raise ValueError("Conflicting Bank of Canada USD/CAD observations on one date.")
        values[day] = value
    return tuple(sorted(values.items()))


def load_boc_usdcad(start: date, end: date, *, read_json: Callable[[str], object]) -> tuple[tuple[date, Decimal], ...]:
    """Use the caller's quota-aware transport; reject any dates outside the request."""
    result = parse_boc_usdcad(read_json(boc_usdcad_request_url(start, end)))
    if any(not start <= day <= end for day, _ in result):
        raise ValueError("Bank of Canada USD/CAD response exceeded the requested dates.")
    return result
