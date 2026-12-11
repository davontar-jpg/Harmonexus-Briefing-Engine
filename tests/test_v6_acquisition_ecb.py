from datetime import date, datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from hbe_v6.acquisition_ecb import ECB_MAX_CSV_BYTES, ecb_fx_url, parse_ecb_fx, parse_ecb_fx_batch


_HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE"


def _row(code="GBP", day="2026-03-04", value="0.81234"):
    return f"EXR.D.{code}.EUR.SP00.A,D,{code},EUR,SP00,A,{day},{value}"


def _csv(*rows):
    return "\ufeff" + "\r\n".join((_HEADER, *rows, ""))


def test_ecb_url_batches_native_quote_currencies_and_bounds_last_observations():
    parsed = urlsplit(ecb_fx_url(["GBP", "AUD", "CHF", "GBP"], observations=32))
    assert (parsed.scheme, parsed.netloc) == ("https", "data-api.ecb.europa.eu")
    assert parsed.path.endswith("/EXR/D.AUD+CHF+GBP.EUR.SP00.A")
    assert parse_qs(parsed.query) == {"format": ["csvdata"], "detail": ["dataonly"], "lastNObservations": ["32"]}
    limited = urlsplit(ecb_fx_url("CHF", start=date(2026, 3, 2), end=date(2026, 3, 3)))
    assert parse_qs(limited.query)["startPeriod"] == ["2026-03-02"]
    assert parse_qs(limited.query)["endPeriod"] == ["2026-03-03"]


@pytest.mark.parametrize("currencies,options", [
    ("NA/GBP", {}), ("USD", {}), ((), {}), ("GBP", {"observations": True}), ("GBP", {"observations": 2601}),
    ("GBP", {"start": date(2026, 3, 5)}),
    ("GBP", {"start": datetime(2026, 3, 5), "end": date(2026, 3, 6)}),
    ("GBP", {"start": date(2026, 3, 6), "end": date(2026, 3, 5)}),
    ("GBP", {"start": date(2000, 3, 4), "end": date(2026, 3, 6)}),
    ("GBP", {"start": date(2026, 3, 4), "end": date(2026, 3, 6), "observations": 3}),
])
def test_ecb_refuses_unqualified_series_or_unbounded_queries(currencies, options):
    with pytest.raises(ValueError):
        ecb_fx_url(currencies, **options)


def test_ecb_fixture_preserves_original_values_without_unit_conversion_or_fill():
    raw = _csv(_row("GBP", day="2026-03-05", value="0.82340"),
               _row(value=""), _row("GBP", "2026-03-03", "0.81234"),
               _row("CHF", "2026-03-04", "0.945"), _row("CHF", "2026-03-04", "0.9450"))
    result = parse_ecb_fx_batch(raw, ("GBP", "CHF", "AUD"))
    assert result == {"GBP": ((date(2026, 3, 3), Decimal("0.81234")), (date(2026, 3, 5), Decimal("0.82340"))),
                      "CHF": ((date(2026, 3, 4), Decimal("0.945")),), "AUD": ()}
    assert str(result["GBP"][-1][1]) == "0.82340"
    assert parse_ecb_fx(_csv(_row()), "GBP") == ((date(2026, 3, 4), Decimal("0.81234")),)


@pytest.mark.parametrize("raw", [
    "not csv",
    _csv(_row("AUD")),
    _csv(_row().replace(",EUR,", ",USD,")),
    _csv(_row().replace(",D,", ",M,")),
    _csv(_row().replace(".SP00.A", ".SP00.E")),
    _csv(_row() + ",extra"),
    _csv(_row(value="NAN")),
    _csv(_row(value="0")),
    _csv(_row(day="2026-02-30")),
    _csv(_row(day="2026-03-07")),
    _csv(_row(), _row(value="0.8312")),
    _csv(_row()) + '"unterminated',
])
def test_ecb_rejects_wrong_quote_series_malformed_values_or_ambiguous_history(raw):
    with pytest.raises(ValueError):
        parse_ecb_fx(raw, "GBP")


def test_ecb_rejects_oversized_payload():
    with pytest.raises(ValueError, match="payload size"):
        parse_ecb_fx("x" * (ECB_MAX_CSV_BYTES + 1), "GBP")
