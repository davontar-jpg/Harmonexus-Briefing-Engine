from datetime import date, datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from hbe_v6.acquisition_bundesbank import (
    BUNDESBANK_DE10Y_SERIES,
    bundesbank_de10y_request,
    parse_bundesbank_de10y,
)


_HEADER = (
    '\ufeff"",'+ BUNDESBANK_DE10Y_SERIES + "," + BUNDESBANK_DE10Y_SERIES + '_FLAGS\n'
    '"",Daily yield of the current 10 year federal bond,\n'
    "Comment (in english),,\n"
    "Decimals,2,\n"
    "Time format code,P1D,\n"
    "category,ZRWR,\n"
    "unit,PROZENT,\n"
    "unit multiplier,One,\n"
    "last update,2026-12-11 12:49:07,\n"
)


def test_dates_and_signed_percent_preserved_with_explicit_gaps_and_corrections():
    payload = _HEADER + (
        "2026-12-08,-0.41,Corrected value\n"
        "2026-12-05,.,Missing value; holiday or weekend\n"
        "2026-12-06,.,No value available\n"
        "2026-12-07,0.00,\n"
        "2026-12-11,3.17,\n"
    )
    assert parse_bundesbank_de10y(payload) == (
        (date(2026, 12, 7), Decimal("0.00")),
        (date(2026, 12, 8), Decimal("-0.41")),
        (date(2026, 12, 11), Decimal("3.17")),
    )


@pytest.mark.parametrize("row", [
    "2026-12-08,NaN,\n", "2026-12-08,3.5,Provisional value\n",
    "2026-12-08,3.61,No value available\n",
    "2026-12-08,.,\n", "2026-12-08,1000.0,\n", "2026-12-08,3.1e0,\n",
    "2026-2-08,3.1,\n", "2026-02-31,3.1,\n",
    "2026-12-07,3.1,\n", "2026-12-07,.,No value available\n",
    "2026-12-08,\"3.2,,\n",
])
def test_malformed_duplicate_or_unqualified_data_fails_closed(row):
    with pytest.raises(ValueError, match="Unqualified Bundesbank"):
        parse_bundesbank_de10y(_HEADER + "2026-12-07,3.28,\n" + row)


def test_series_frequency_units_required_and_no_coverage_not_a_success():
    for header in (
        _HEADER.replace("WT1010", "WT2020"),
        _HEADER.replace("P1D", "P1M"),
        _HEADER.replace("PROZENT", "INDEX"),
        _HEADER.replace("unit multiplier,One,", "unit multiplier,Thousand,"),
        _HEADER + "unit,PROZENT,\n",
    ):
        with pytest.raises(ValueError, match="Unqualified Bundesbank"):
            parse_bundesbank_de10y(header + "2026-12-07,3.28,\n")
    with pytest.raises(ValueError, match="Unqualified Bundesbank"):
        parse_bundesbank_de10y(_HEADER + "2026-12-06,.,No value available\n")


def test_request_bounds_one_allowlisted_url_with_only_non_sensitive_parameters():
    url = urlsplit(bundesbank_de10y_request(date(2001, 10, 1), date(2026, 12, 11)))
    assert (url.scheme, url.netloc) == ("https", "api.statistiken.bundesbank.de")
    assert parse_qs(url.query) == {"format": ["csv"], "lang": ["en"], "startPeriod": ["2001-10-01"],
                                   "endPeriod": ["2026-12-11"]}
    for bad in ("2026-12-11", datetime(2026, 12, 11), date(2026, 12, 12)):
        with pytest.raises(ValueError, match="Invalid Bundesbank request dates"):
            bundesbank_de10y_request(bad, date(2026, 12, 11))
