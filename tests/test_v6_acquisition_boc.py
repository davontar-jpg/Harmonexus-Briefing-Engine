from datetime import date, datetime
from decimal import Decimal

import pytest

from hbe_v6.acquisition_boc import (
    BOC_USDCAD_FIRST_DATE,
    BOC_USDCAD_SERIES,
    BOC_USDCAD_UNIT,
    boc_usdcad_request_url,
    load_boc_usdcad,
    parse_boc_usdcad,
)


def _packet(*observations):
    # Synthetic rates; do not copy the provider's raw archive into the repo.
    return {
        "seriesDetail": {
            BOC_USDCAD_SERIES: {
                "dateFormat": "daily",
                "metadata": {"unit": BOC_USDCAD_UNIT, "frequency": "Business daily"},
            },
        },
        "observations": [{"d": day, BOC_USDCAD_SERIES: {"v": value}} for day, value in observations],
    }


def test_boc_sorts_deduplicates_and_skips_missing_rates():
    payload = _packet(("2025-02-05", "1.2345"), ("2025-02-03", "1.0000"),
                      ("2025-02-04", "Not available"), ("2025-02-05", "1.23450"))
    assert parse_boc_usdcad(payload) == (
        (date(2025, 2, 3), Decimal("1.0000")), (date(2025, 2, 5), Decimal("1.2345")),
    )
    assert parse_boc_usdcad(_packet()) == ()


@pytest.mark.parametrize("value", ["NaN", "Infinity", "0", "-1.2345", 1.2345, {"unknown": True}, "1e0"])
def test_boc_rejects_malformed_or_nonpositive_observations(value):
    with pytest.raises(ValueError, match="indicative rate"):
        parse_boc_usdcad(_packet(("2025-02-05", value)))


def test_boc_rejects_conflicting_or_mislabeled_series():
    with pytest.raises(ValueError, match="Conflicting"):
        parse_boc_usdcad(_packet(("2025-02-05", "1.2345"), ("2025-02-05", "1.4321")))
    payload = _packet(("2025-02-05", "1.2345"))
    payload["seriesDetail"][BOC_USDCAD_SERIES]["metadata"]["unit"] = "US dollars per Canadian dollar"
    with pytest.raises(ValueError, match="denomination"):
        parse_boc_usdcad(payload)


@pytest.mark.parametrize("day", ["2025-02-30", "20250205", "2025-W06-3", "2025-02-08", "2017-02-28"])
def test_boc_rejects_unqualified_dates(day):
    with pytest.raises(ValueError, match="date"):
        parse_boc_usdcad(_packet((day, "1.2345")))


def test_boc_builds_bounded_request_and_rejects_out_of_range_payload():
    start, end = date(2025, 2, 3), date(2025, 2, 4)
    url = boc_usdcad_request_url(start, end)
    assert url == ("https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json"
                   "?start_date=2025-02-03&end_date=2025-02-04")
    assert load_boc_usdcad(start, end, read_json=lambda _: _packet(("2025-02-03", "1.2345"))) == (
        (start, Decimal("1.2345")),
    )
    with pytest.raises(ValueError, match="exceeded"):
        load_boc_usdcad(start, end, read_json=lambda _: _packet(("2025-02-05", "1.2345")))
    for a, b in ((end, start), (date(2017, 2, 28), end), (BOC_USDCAD_FIRST_DATE, date(2040, 1, 1)),
                 (datetime(2025, 2, 3), end)):
        with pytest.raises(ValueError, match="date window"):
            boc_usdcad_request_url(a, b)
