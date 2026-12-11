"""Read-only adapter tests use V5-shaped inputs, never a connected workbook."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import unittest

from hbe_v6.contracts import EvidenceStatus
from hbe_v6.legacy import project_legacy_evidence


NOW = datetime(2026, 12, 11, 14, tzinfo=timezone.utc)
PUBLISHED = NOW - timedelta(minutes=3)
CLOSE = NOW - timedelta(minutes=5)


def score(instrument="XAGUSD"):
    return {
        "As Of": PUBLISHED.isoformat(), "Instrument": instrument, "Direction": "Bearish",
        "Regime": "Bearish", "Regime Age (Trading Days)": "8",
        "Confidence": "41", "Strength": "6.8", "Directional Score": "-3.1",
        "Material Change": "TRUE", "Score Change": "-1.5",
        "Strongest Drivers": json.dumps([{"factor": "REAL10Y", "weight": -0.25, "contribution": -0.22,
                                          "rawValue": "hidden raw credential", "source": "https://private.invalid"}]),
        "Contradictions": [{"factor": "OI", "confidence": 40, "contribution": 0.09}],
        "Primary Drivers": [{"factor": "COMMERCIAL", "delta": -0.14}],
        "Seasonal Watch": {"instrument": instrument, "kind": "reversal", "status": "WATCH",
                           "sampleSize": 0, "title": "hidden raw credential"},
    }


def runtime():
    return {
        "schema": "harmonexus.operational-auction.v1", "asOf": NOW.isoformat(),
        "auction": {
            "instrument": "XAGUSD", "state": "current_verified_observation", "provider": "biquote",
            "environment": "live", "granularity": "5 minutes", "price": 42.05,
            "observedAt": CLOSE.isoformat(), "windowBasis": "UTC calendar windows",
            "daily": {"range": 1.2,
                      "high": {"value": 42.1, "barAt": (CLOSE - timedelta(minutes=5)).isoformat()},
                      "low": {"value": 40.9, "barAt": (CLOSE - timedelta(minutes=10)).isoformat()}},
            "weekly": None, "boundary": {"day": "2026-12-10", "high": 42.01, "low": 40.1},
            "acceptance": "above", "raw_message": "hidden raw credential",
        },
    }


def trend():
    return {
        "version": "xagusd-trend-preservation.1", "instrument": "XAGUSD", "status": "historical_only",
        "operationalValidated": False, "brokerPointVerified": False,
        "long": {"first": "2015-01-01T23:00:00Z", "last": "2025-12-31T21:55:00Z", "horizons": {
            "weekly": {"directions": {"Bullish": {"retrospective": {
                "reference": 0.595, "recovered": {"n": 109},
            }}}}
        }},
    }


class LegacyProjectionTests(unittest.TestCase):
    def project(self, instrument="XAGUSD", *, source_mode="live", scores=None, packet=None, study=None):
        return project_legacy_evidence(instrument, score=scores, runtime=packet, now=NOW,
                                       source_mode=source_mode, trend=study)

    def test_separates_raw_direction_strength_and_publication_from_market_close(self):
        record = score()
        result = self.project(scores=record, packet=runtime())
        self.assertEqual(result["directional_score"].value, {"signed_calibrated": -6.8,
                         "normalized_directional": -3.1, "calibrated_strength": 6.8})
        self.assertEqual(result["direction"].value, "Bearish")
        self.assertEqual(result["directional_score"].status, EvidenceStatus.MODELED)
        self.assertEqual(result["directional_score"].published_at, PUBLISHED)
        self.assertIsNone(result["directional_score"].observed_at)
        self.assertEqual(result["data_freshness"].value["score_published_at"], PUBLISHED.isoformat())
        price = result["price_observation"]
        self.assertEqual(price.status, EvidenceStatus.OBSERVED)
        self.assertEqual(price.observed_at, CLOSE)
        self.assertEqual(price.published_at, NOW)
        self.assertEqual(price.value["price"], 42.05)
        self.assertEqual(result["confidence"].value, 41)
        self.assertEqual(result["regime_age"].value, 8)
        self.assertEqual(result["material_changes"].value["calibrated_strength_delta"], -1.5)
        self.assertNotIn("sample_size", result["seasonality"].value)
        self.assertEqual(record, score(), "Projection must not change its input.")

    def test_non_silver_does_not_inherit_silver_evidence(self):
        result = self.project("GOLD", scores=score("GOLD"), packet=runtime(), study=trend())
        self.assertEqual(result["direction"].value, "Bearish")
        self.assertEqual(result["price_observation"].status, EvidenceStatus.UNSUPPORTED)
        self.assertIsNone(result["price_observation"].value)
        self.assertNotIn("trend_preservation", result)
        self.assertNotIn("direction", self.project("GOLD", scores=score()))
        wrong_candle = runtime()
        wrong_candle["auction"]["instrument"] = "GOLD"
        self.assertEqual(self.project(packet=wrong_candle)["price_observation"].status, EvidenceStatus.UNAVAILABLE)

    def test_provider_failure_or_missing_evidence_never_fabricates_a_price(self):
        packet = runtime()
        packet["auction"] = {"provider": "biquote", "state": "rate_limited", "price": 0}
        for source in (packet, None):
            result = self.project(packet=source)
            self.assertEqual(result["price_observation"].status, EvidenceStatus.UNAVAILABLE)
            self.assertIsNone(result["price_observation"].value)
            self.assertIsNone(result["operational_validation"].value)
        packet["auction"].update(state="unrecognized hidden raw credential")
        self.assertNotIn("hidden raw credential", repr(self.project(packet=packet)))

    def test_allows_only_known_derived_fields_not_raw_sources_or_credentials(self):
        snapshot = self.project(scores=score(), packet=runtime())
        export = json.dumps({key: ev.to_dict() for key, ev in snapshot.items()})
        self.assertNotIn("hidden raw credential", export)
        self.assertNotIn("https://", export)
        self.assertNotIn("rawValue", export)
        self.assertNotIn("weekly", snapshot["range_intelligence"].value)
        self.assertFalse(snapshot["session_convention"].value["broker_session_verified"])
        self.assertFalse(snapshot["auction_intelligence"].value["verified_order_book"])
        self.assertFalse(snapshot["operational_validation"].value["execution_eligibility_established"])

    def test_demo_fixture_and_archive_values_are_not_promoted_to_live(self):
        for mode, expected in (("fixture", EvidenceStatus.MODELED), ("demo", EvidenceStatus.MODELED),
                               ("archive", EvidenceStatus.HISTORICAL_DESCRIPTIVE)):
            with self.subTest(mode=mode):
                result = self.project(source_mode=mode, scores=score(), packet=runtime(), study=trend())
                self.assertEqual(result["price_observation"].status, expected)
                self.assertEqual(result["price_observation"].value["source_mode"], mode)
                self.assertNotIn("operational_validation", result)
                self.assertEqual(result["trend_preservation"].status, EvidenceStatus.HISTORICAL_DESCRIPTIVE)
                self.assertFalse(result["research_qualification"].value["broker_point_verified"])

    def test_staleness_uses_independent_published_and_observation_clocks(self):
        record = score()
        packet = runtime()
        row = packet["auction"]
        row["observedAt"] = (NOW - timedelta(minutes=21)).isoformat()
        result = self.project(scores=record, packet=packet)
        self.assertEqual(result["directional_score"].status, EvidenceStatus.MODELED)
        self.assertEqual(result["price_observation"].status, EvidenceStatus.STALE)
        self.assertIsNone(result["price_observation"].value)
        record["As Of"] = (NOW - timedelta(hours=49)).isoformat()
        result = self.project(scores=record, packet=runtime())
        self.assertEqual(result["directional_score"].status, EvidenceStatus.STALE)
        self.assertEqual(result["price_observation"].status, EvidenceStatus.OBSERVED)

    def test_rejects_date_only_future_and_naive_times(self):
        for invalid in ("2026-12-11", "2026-12-11T14:00:00", (NOW + timedelta(seconds=1)).isoformat()):
            with self.subTest(invalid=invalid):
                record, packet = score(), deepcopy(runtime())
                record["As Of"] = invalid
                packet["auction"]["observedAt"] = invalid
                result = self.project(scores=record, packet=packet)
                self.assertNotIn("directional_score", result)
                self.assertEqual(result["price_observation"].status, EvidenceStatus.UNAVAILABLE)

    def test_does_not_promote_empty_legacy_neutral_but_preserves_real_neutral(self):
        record = score()
        record.update({"Evidence Status": "INSUFFICIENT EVIDENCE", "Confidence": "0",
                       "Strongest Drivers": "[]", "Direction": "Neutral", "Directional Score": 0, "Strength": 1})
        self.assertNotIn("directional_score", self.project(scores=record))
        record.update({"Evidence Status": "WEAK", "Confidence": "60"})
        reading = self.project(scores=record)["directional_score"]
        self.assertEqual(reading.value["signed_calibrated"], 0)
        self.assertEqual(reading.value["calibrated_strength"], 1)


if __name__ == "__main__":
    unittest.main()
