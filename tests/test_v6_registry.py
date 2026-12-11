"""Character 01: registry identity parity and purpose-safe metadata."""
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import re

import pytest

from hbe_v6.registry import RegistryError, _no_duplicate_keys, _parse_registry, load_registry, resolve_provider_symbol


ROOT = Path(__file__).resolve().parents[1]
EXPECTED = (
    "XAGUSD", "GOLD", "COPPER", "PLATINUM", "US30", "SPX500", "NAS100",
    "RUSSELL2000", "DXY", "EURUSD", "GBPUSD", "GBPJPY", "EURJPY", "USDJPY",
    "USDDKK", "US2Y", "US5Y", "US10Y", "US30Y",
)
BOUND_REVISION = "93308c026093ee2da8d6f6c113943ff24798b9d8"


def test_registry_preserves_nineteen_legacy_identities_and_active_order():
    registry = load_registry()
    legacy = (ROOT / "src" / "00_Config.gs").read_text(encoding="utf-8")
    definitions = re.findall(r"^  ([A-Z0-9]+): instrument_\('([^']+)', '([^']+)',", legacy, re.MULTILINE)
    assert tuple(registry) == EXPECTED == tuple(row[0] for row in definitions)
    assert tuple((row.id, row.name, row.asset_class) for row in registry.values()) == tuple(definitions)
    assert [row.id for row in registry.values() if row.priority == "flagship"] == ["XAGUSD"]
    assert all(row.display_symbol == row.id for row in registry.values())


def test_archived_provider_symbols_match_research_library_without_unsupported_series():
    library = json.loads((ROOT / "data" / "research" / "harmonexus_research_library.normalized.json").read_text(encoding="utf-8"))
    expected = {(row["engine_instrument"], row["research_symbol"]) for row in library["instrument_map"] if row["supported"]}
    actual = {(row.id, mapping.symbol) for row in load_registry().values() for mapping in row.provider_symbols
              if mapping.provider == "research_library" and mapping.purpose == "historical_research"}
    assert actual == expected
    assert {ident for ident, _ in actual} == set(EXPECTED)
    assert all(mapping.access == "historical_only" for row in load_registry().values()
               for mapping in row.provider_symbols if mapping.provider == "research_library")


def test_provider_resolution_is_purpose_scoped_and_uses_bound_identity():
    biquote = resolve_provider_symbol("biquote", "xagusd", purpose="indicative_otc_midpoint")
    oanda = resolve_provider_symbol("oanda_v20", "XAG_USD", purpose="indicative_otc_midpoint")
    assert biquote is oanda is load_registry()["XAGUSD"]
    assert resolve_provider_symbol("oanda_v20", "XAG_USD", purpose="historical_research") is None
    assert resolve_provider_symbol("research_library", "COMEX_DL_SI1!, 60(2)", purpose="indicative_otc_midpoint") is None
    assert resolve_provider_symbol("cftc_legacy", "COPPER- #1 - COMMODITY EXCHANGE INC.", purpose="positioning_proxy").id == "COPPER"
    assert resolve_provider_symbol("cftc_legacy", "COPPER-GRADE #1 - COMMODITY EXCHANGE INC.", purpose="positioning_proxy") is None
    assert resolve_provider_symbol("fred", "DGS10", purpose="reference_yield").id == "US10Y"
    assert resolve_provider_symbol("fred", "VIXCLS", purpose="reference_yield") is None
    assert {p.source_revision for row in load_registry().values() for p in row.provider_symbols
            if p.provider != "research_library"} == {BOUND_REVISION}
    yen = resolve_provider_symbol("cftc_tff", "JAPANESE YEN - CHICAGO MERCANTILE EXCHANGE", purpose="positioning_proxy")
    assert yen.id == "USDJPY"
    assert "quote convention differs" in next(m.notes for m in yen.provider_symbols if m.provider == "cftc_tff")


def test_fred_series_match_v5_and_no_cftc_adapters_are_invented():
    baseline = (ROOT / "src" / "00_Config.gs").read_text(encoding="utf-8")
    expected = set(re.findall(r"\b(US2Y|US5Y|US10Y|US30Y): '(DGS\d+)'", baseline))
    actual = {(row.id, mapping.symbol) for row in load_registry().values()
              for mapping in row.provider_symbols if mapping.provider == "fred"}
    assert len(expected) == 4 and actual == expected
    for ident in ("GBPJPY", "EURJPY", "USDDKK"):
        assert all(mapping.purpose != "positioning_proxy" for mapping in load_registry()[ident].provider_symbols)


def test_snapshot_comes_from_runtime_and_unknown_metadata_is_not_zero():
    for row in load_registry().values():
        public = row.to_dict()
        assert json.loads(json.dumps(public, allow_nan=False)) == public
        assert public["execution_point_convention"] is None
        assert public["data_availability"]["current_availability"] is None
        assert public["operational_eligibility"] == {
            "decision_support": True, "execution": False, "current_analysis_eligibility": None,
        }
        assert public["session_calendar"] is public["trading_timezone"] is None
        assert "weights" not in public
    registry = load_registry()
    assert registry["US10Y"].quote_currency is None
    assert registry["US10Y"].price_unit == "percent_yield"
    assert registry["GOLD"].price_unit is None and registry["GOLD"].quote_currency is None
    assert registry["USDJPY"].quote_currency == "JPY"
    assert registry["XAGUSD"].to_dict()["data_availability"]["conditional_purposes"] == ["indicative_otc_midpoint"]


def test_registry_and_definitions_are_immutable_but_json_is_independent():
    registry = load_registry()
    gold = registry["GOLD"]
    with pytest.raises(TypeError):
        registry["NEW"] = gold
    with pytest.raises(FrozenInstanceError):
        gold.name = "Changed"
    value = gold.to_dict()
    value["provider_symbols"][0]["symbol"] = "Changed"
    assert gold.to_dict() != value


def raw_registry():
    return json.loads((ROOT / "hbe_v6" / "instrument_registry.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("mutation, diagnostic", [
    (lambda raw: raw.update(schema_version=True), "schema"),
    (lambda raw: raw["instruments"].append(raw["instruments"][0]), "Duplicate instrument"),
    (lambda raw: raw["instruments"][0].update(related_instruments=["VIX"]), "related instrument"),
    (lambda raw: raw["instruments"][0].update(related_instruments=["XAGUSD"]), "related instrument"),
    (lambda raw: raw["instruments"][0].update(priority="standard"), "sole flagship"),
    (lambda raw: raw["instruments"][0].update(quote_currency=0), "quote currency"),
    (lambda raw: raw["instruments"][0].update(price_unit={}), "price unit"),
    (lambda raw: raw["instruments"][0]["provider_symbols"][0].update(access="historical_only"), "purpose or access"),
    (lambda raw: raw["instruments"][0]["provider_symbols"].append(raw["instruments"][0]["provider_symbols"][0]), "Duplicate provider"),
    (lambda raw: raw["instruments"][0]["provider_symbols"][0].update(source="../private/secret.json"), "repository-relative"),
])
def test_invalid_registry_is_rejected_without_echoing_values(mutation, diagnostic):
    raw = raw_registry()
    mutation(raw)
    with pytest.raises(RegistryError, match=f"(?i){diagnostic}") as caught:
        _parse_registry(raw)
    assert "secret.json" not in str(caught.value)


def test_duplicate_raw_json_fields_fail_closed():
    with pytest.raises(RegistryError, match="Duplicate JSON"):
        json.loads('{"version": 1, "version": 2}', object_pairs_hook=_no_duplicate_keys)
