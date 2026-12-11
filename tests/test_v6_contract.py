"""Production-shaped, explicitly synthetic fixture integration for V6 Character 01."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path

import pandas as pd
import pytest

from hbe_v6.contracts import FACETS, SCHEMA, SOURCE_MODES, Evidence, EvidenceStatus, InstrumentIntelligence, Provenance
from hbe_v6.projections import PROJECTION_SCHEMA, Consumer, project
from hbe_v6.registry import load_registry, resolve_provider_symbol
from hbe_v6.snapshot import RuntimeContractError, build_snapshot, build_workbook_snapshot, decode_hel035
from live_sheet_reader import read_sheet_frames

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/v6_intelligence_cases.json").read_text(encoding="utf-8"))
WORKBOOK = FIXTURE["workbook_overlay"]
NOW = datetime.fromisoformat(FIXTURE["as_of"])
PUBLISHED = datetime.fromisoformat(FIXTURE["publication_time"])
PROVENANCE = (Provenance("Synthetic/HBE V6", "v6_intelligence_cases.json"),)


def chunks(packet):
    data = json.dumps(packet)
    parts = data[:111], data[111:]
    return [
        {"Runtime ID": packet["runtime_id"], "Chunk Count": "2", "Chunk Index": str(index), "Payload Chunk": part}
        for index, part in enumerate(parts, start=1)
    ]


def complete_silver():
    assert FIXTURE["fixture_only"] is True
    evidence = {facet: Evidence(EvidenceStatus(status), value, provenance=PROVENANCE,
                                published_at=PUBLISHED)
                for facet, (status, value) in FIXTURE["complete_silver"].items()}
    return InstrumentIntelligence(load_registry()["XAGUSD"].to_dict(), evidence, NOW, "fixture")


def test_complete_fixture_schema_alignment_and_immutability():
    complete = complete_silver()
    data = complete.to_dict()
    schema = json.loads((ROOT / "contracts/instrument-intelligence.v1.schema.json").read_text(encoding="utf-8"))
    assert set(data) == set(schema["required"])
    assert data["schema"] == schema["properties"]["schema"]["const"] == SCHEMA
    assert tuple(FACETS) == tuple(schema["properties"]["evidence"]["required"]) == tuple(data["evidence"])
    assert list(SOURCE_MODES) == schema["properties"]["source_mode"]["enum"]
    assert [value.value for value in EvidenceStatus] == schema["$defs"]["evidence"]["properties"]["status"]["enum"]
    assert all(facet["value"] is not None for facet in data["evidence"].values())
    assert data["source_mode"] == "fixture"
    assert data["evidence"]["trend_preservation"]["status"] == "historical_descriptive"
    assert data["evidence"]["operational_validation"]["status"] == "modeled"
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    data["evidence"]["price_observation"]["value"]["price"] = 0
    assert complete.evidence["price_observation"].value["price"] != 0
    with pytest.raises(TypeError):
        complete.evidence["price_observation"].value["price"] = 0


@pytest.mark.parametrize("status", (EvidenceStatus.UNAVAILABLE, EvidenceStatus.UNSUPPORTED))
def test_unknown_evidence_never_accepts_zero_or_omits_reason(status):
    with pytest.raises(ValueError, match="null value"):
        Evidence(status, 0, reason="No qualified value.")
    with pytest.raises(ValueError, match="reason"):
        Evidence(status)


def test_temporal_and_authority_claims_fail_closed():
    with pytest.raises(ValueError, match="observation timestamp"):
        Evidence(EvidenceStatus.OBSERVED, 1, provenance=PROVENANCE, published_at=PUBLISHED)
    with pytest.raises(ValueError, match="timestamp"):
        Evidence(EvidenceStatus.VALIDATED_OPERATIONAL, False, provenance=PROVENANCE)
    with pytest.raises(ValueError, match="UTC offset"):
        Evidence(EvidenceStatus.OBSERVED, 1, NOW.replace(tzinfo=None), PROVENANCE)
    with pytest.raises(ValueError, match="postdate its publication"):
        Evidence(EvidenceStatus.OBSERVED, 1, NOW, PROVENANCE, published_at=PUBLISHED)
    with pytest.raises(ValueError, match="known time"):
        Evidence(EvidenceStatus.STALE, 1, provenance=PROVENANCE, reason="Expired.")
    complete = complete_silver()
    observed = Evidence(EvidenceStatus.OBSERVED, 29, NOW, PROVENANCE)
    with pytest.raises(ValueError, match="Non-live"):
        replace(complete, evidence={**complete.evidence, "price_observation": observed})
    with pytest.raises(ValueError, match="postdate"):
        replace(complete, source_mode="live",
                evidence={**complete.evidence, "price_observation": replace(observed, observed_at=NOW+timedelta(seconds=1))})
    with pytest.raises(ValueError, match="every named facet"):
        replace(complete, evidence={})


@pytest.mark.parametrize("value", (float("nan"), float("inf"), {"private_key": "sentinel"}, {"api_key": "sentinel"}))
def test_serializable_value_boundaries(value):
    with pytest.raises(ValueError) as error:
        Evidence(EvidenceStatus.MODELED, value, provenance=PROVENANCE)
    assert "sentinel" not in str(error.value)


def test_all_consumer_projections_keep_canonical_evidence_and_identify_projection():
    complete = complete_silver()
    canonical = complete.to_dict()
    for consumer in Consumer:
        packet = project(complete, consumer)
        assert packet["schema"] == PROJECTION_SCHEMA != SCHEMA
        assert packet["canonical_schema"] == SCHEMA
        assert packet["consumer"] == consumer.value
        assert packet["source_mode"] == "fixture"
        assert packet["instrument"]["id"] == "XAGUSD"
        assert packet["evidence"]["directional_score"] == canonical["evidence"]["directional_score"]
        assert all(value == canonical["evidence"][name] for name, value in packet["evidence"].items())
    assert "historical_analogs" not in project(complete, Consumer.TELEGRAM)["evidence"]
    assert len(project(complete, Consumer.EMAIL)["evidence"]) == len(FACETS)


@pytest.mark.parametrize("scenario", tuple(WORKBOOK["scenarios"]))
def test_workbook_overlay_fail_closed_scenarios(scenario):
    case = WORKBOOK["scenarios"][scenario]
    packet = deepcopy(WORKBOOK["runtime"])
    packet["operational_intelligence"]["auction"].update(case.get("auction_override", {}))
    # "live" exercises the adapter's live-source validation in this isolated
    # test only. The on-disk fixture is never read by an application loader.
    snapshot = build_snapshot(WORKBOOK["score_rows"], runtime_rows=reversed(chunks(packet)),
                              now=NOW, source_mode="live")
    assert len(snapshot) == 19
    entry = snapshot[case["instrument"]]
    price = entry.evidence["price_observation"]
    assert price.status.value == case["price_status"] and price.value is None and price.reason
    if "score_status" in case:
        assert entry.evidence["directional_score"].status.value == case["score_status"]
    if scenario == "stale_market_observation":
        assert price.observed_at < PUBLISHED
        assert entry.evidence["directional_score"].status is EvidenceStatus.MODELED
    if "provider" in case:
        assert resolve_provider_symbol(case["provider"], case["symbol"], purpose=case["purpose"]) is None
        trend = entry.evidence["trend_preservation"]
        assert trend.status.value == case["trend_status"] and trend.value is None and trend.reason
    if case["instrument"] != "XAGUSD":
        assert entry.runtime_id is None


@pytest.mark.parametrize("mutation", ("missing_chunk", "duplicate_chunk", "different_id", "bad_version",
                                      "wrong_target", "duplicate_json", "nonfinite_json"))
def test_runtime_transport_rejection_leaves_score_available(mutation):
    packet = deepcopy(WORKBOOK["runtime"])
    if mutation == "bad_version":
        packet["runtime_version"] = "unapproved"
    if mutation == "wrong_target":
        packet["target_instrument"] = "GOLD"
    if mutation == "nonfinite_json":
        packet["operational_intelligence"]["auction"]["price"] = float("nan")
    rows = chunks(packet)
    if mutation == "missing_chunk":
        rows.pop()
    if mutation == "duplicate_chunk":
        rows.append(rows[-1])
    if mutation == "different_id":
        rows[-1]["Runtime ID"] = "HEL-035:another"
    if mutation == "duplicate_json":
        rows[0]["Payload Chunk"] = '{"target_instrument":"XAGUSD",' + rows[0]["Payload Chunk"][1:]
    with pytest.raises(RuntimeContractError):
        decode_hel035(rows)
    result = build_snapshot(WORKBOOK["score_rows"], runtime_rows=rows, now=NOW, source_mode="live")["XAGUSD"]
    assert result.runtime_id is None
    assert result.evidence["directional_score"].status is EvidenceStatus.MODELED
    assert result.evidence["price_observation"].reason == "invalid_runtime_transport"
    assert result.evidence["operational_validation"].status is EvidenceStatus.UNAVAILABLE


def test_duplicate_scores_quarantine_only_that_instrument_and_preserve_observation():
    silver, gold = WORKBOOK["score_rows"]
    records = [silver, gold, {**gold, "Direction": "Bullish"}, {**gold, "Instrument": "unregistered"}]
    result = build_snapshot(records, runtime_rows=chunks(WORKBOOK["runtime"]), now=NOW, source_mode="live")
    assert len(result) == 19
    assert result["GOLD"].evidence["direction"].reason == "ambiguous_score_rows"
    assert result["XAGUSD"].evidence["direction"].value == "Bullish"
    assert result["XAGUSD"].evidence["price_observation"].status is EvidenceStatus.OBSERVED
    validation = result["XAGUSD"].evidence["operational_validation"]
    assert validation.status is EvidenceStatus.VALIDATED_OPERATIONAL
    assert validation.value["execution_eligibility_established"] is False


def test_existing_batched_sheet_loader_can_feed_snapshot_without_refresh_or_write():
    runtime_rows = chunks(WORKBOOK["runtime"])
    original_score = WORKBOOK["score_rows"][0]
    headers = ["As Of", "Instrument", "Direction", "Strength", "Directional Score", "Confidence"]
    local_time = pd.Timestamp(PUBLISHED).tz_convert("America/Los_Angeles").tz_localize(None)
    serial = (local_time-pd.Timestamp("1899-12-30")) / pd.Timedelta(days=1)
    runtime_columns = list(runtime_rows[0])

    class Workbook:
        def fetch_sheet_metadata(self, *, params):
            return {"properties": {"timeZone": "America/Los_Angeles"},
                    "sheets": [{"properties": {"title": name}} for name in ("Instrument_Scores", "HEL_035_Runtime")]}

        def values_batch_get(self, ranges, *, params):
            if params["valueRenderOption"] == "UNFORMATTED_VALUE":
                assert ranges == ["'Instrument_Scores'!A1:B2"]
                return {"valueRanges": [{"values": [headers[:2], [serial, "XAGUSD"]]}]}
            assert ranges == ["'Instrument_Scores'", "'HEL_035_Runtime'"]
            return {"valueRanges": [{"values": [headers, ["1/13/2026"]+[original_score[key] for key in headers[1:]]]},
                                    {"values": [runtime_columns]+[[row[key] for key in runtime_columns] for row in runtime_rows]}]}

    frames = read_sheet_frames(Workbook())
    result = build_workbook_snapshot(frames, now=NOW, source_mode="fixture")["XAGUSD"]
    assert result.evidence["directional_score"].published_at == PUBLISHED
    assert result.evidence["directional_score"].observed_at is None
    assert result.evidence["price_observation"].observed_at < PUBLISHED
    assert result.evidence["price_observation"].status is EvidenceStatus.MODELED
    assert result.evidence["operational_validation"].status is EvidenceStatus.UNAVAILABLE
