"""Read the Deutsche Bundesbank's daily current-issue German 10-year yield.

This is a nominal annual yield in percentage points, not a continuous
constant-maturity or futures series. The original dates and values are
preserved, including negative and zero yields.
"""
from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from io import StringIO
import re
from urllib.parse import urlencode


BUNDESBANK_DE10Y_SERIES = "BBSSY.D.REN.EUR.A630.000000WT1010.A"
_ENDPOINT = "https://api.statistiken.bundesbank.de/rest/data/BBSSY/D.REN.EUR.A630.000000WT1010.A"
BUNDESBANK_DE10Y_URL = _ENDPOINT + "?format=csv&lang=en"
BUNDESBANK_DE10Y_SOURCE = "Source: Deutsche Bundesbank"
BUNDESBANK_DE10Y_TERMS = "https://www.bundesbank.de/en/homepage/terms-of-use-regarding-the-reuse-of-escb-statistics-621210"
BUNDESBANK_DE10Y_MAX_BYTES = 1_048_576
_MANDATORY_METADATA = {"Time format code": "P1D", "unit": "PROZENT", "unit multiplier": "One"}
_VALUE_FLAGS = {"", "Corrected value"}
_ABSENCE_FLAGS = {"No value available", "Missing value; holiday or weekend"}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_NUMBER = re.compile(r"-?\d{1,3}(?:\.\d{1,8})?", re.ASCII)
_INVALID = "Unqualified Bundesbank daily 10-year yield data."


def bundesbank_de10y_request(start: date, end: date) -> str:
    """One bounded public CSV call, with no account or personal inputs."""
    if type(start) is not date or type(end) is not date or not date(1900, 1, 1) <= start <= end:
        raise ValueError("Invalid Bundesbank request dates.")
    return BUNDESBANK_DE10Y_URL + "&" + urlencode({"startPeriod": start.isoformat(), "endPeriod": end.isoformat()})


def parse_bundesbank_de10y(payload: str) -> tuple[tuple[date, Decimal], ...]:
    """Accept the exact dated nominal-yield feed, omitting explicit gaps.

    The publisher's current corrected values are permitted; no historical
    vintages or market-session timestamps are inferred. Unknown status flags,
    malformed dates, duplicate dates or a changed series/unit fail closed.
    """
    if not isinstance(payload, str) or len(payload) > BUNDESBANK_DE10Y_MAX_BYTES:
        raise ValueError(_INVALID)
    data = csv.reader(StringIO(payload.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        if next(data, None) != ["", BUNDESBANK_DE10Y_SERIES, BUNDESBANK_DE10Y_SERIES + "_FLAGS"]:
            raise ValueError(_INVALID)
        metadata: dict[str, str] = {}
        seen: set[date] = set()
        qualified: list[tuple[date, Decimal]] = []
        for row in data:
            if not row:
                continue
            if len(row) != 3:
                raise ValueError(_INVALID)
            key, value, flag = (cell.strip() for cell in row)
            if not _DATE.fullmatch(key):
                if seen or any(c.isdigit() for c in key[:1]):
                    raise ValueError(_INVALID)
                if key in _MANDATORY_METADATA:
                    if key in metadata:
                        raise ValueError(_INVALID)
                    metadata[key] = value
                continue
            day = date.fromisoformat(key)
            if day in seen or day.year < 1900:
                raise ValueError(_INVALID)
            seen.add(day)
            if value == "." and flag in _ABSENCE_FLAGS:
                continue
            if flag not in _VALUE_FLAGS or not _NUMBER.fullmatch(value):
                raise ValueError(_INVALID)
            number = Decimal(value)
            if not Decimal("-100") < number < Decimal("100"):
                raise ValueError(_INVALID)
            qualified.append((day, number))
        if metadata != _MANDATORY_METADATA or not qualified:
            raise ValueError(_INVALID)
        return tuple(sorted(qualified))
    except (csv.Error, ValueError):
        raise ValueError(_INVALID) from None
