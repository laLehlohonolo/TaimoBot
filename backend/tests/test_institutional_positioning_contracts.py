import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from app.institutional_positioning.contracts import (
    Cohort,
    ContractValidationError,
    EligibilityStatus,
    MappingStatus,
    PositionScope,
    QualityStatus,
    ReportFamily,
    ReportLayout,
    PositioningObservation,
    point_in_time_eligibility,
)


PUBLISHED = datetime(2026, 11, 27, 20, 30, tzinfo=timezone.utc)
RETRIEVED = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)


def make_observation(**overrides):
    values = {
        "source_id": "CFTC",
        "dataset_id": "COT_DISAGGREGATED_FUTURES_ONLY_SHORT",
        "source_record_id": "gold-2026-11-24",
        "contract_market_code": "088691",
        "contract_name": "GOLD - COMMODITY EXCHANGE INC.",
        "report_family": ReportFamily.DISAGGREGATED,
        "cohort": Cohort.MANAGED_MONEY,
        "position_scope": PositionScope.FUTURES_ONLY,
        "report_layout": ReportLayout.SHORT,
        "report_date": date(2026, 11, 24),
        "published_at": PUBLISHED,
        "retrieved_at": RETRIEVED,
        "source_updated_at": None,
        "schema_version": "cftc-cot-v1",
        "raw_payload_hash": "a" * 64,
        "mapping_status": MappingStatus.REVIEWED,
        "mapping_version": "comex-gold-v1",
        "quality_status": QualityStatus.VALID,
        "provenance_uri": "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm",
        "license_notes": "Public CFTC report; source attribution retained.",
    }
    values.update(overrides)
    return PositioningObservation(**values)


class PositioningObservationContractTests(unittest.TestCase):
    def test_valid_disaggregated_observation_is_accepted(self):
        observation = make_observation()
        self.assertEqual(observation.report_family, ReportFamily.DISAGGREGATED)
        self.assertEqual(observation.cohort, Cohort.MANAGED_MONEY)

    def test_futures_and_options_combined_scope_is_explicitly_supported(self):
        observation = make_observation(
            position_scope=PositionScope.FUTURES_AND_OPTIONS_COMBINED
        )
        self.assertEqual(
            observation.position_scope,
            PositionScope.FUTURES_AND_OPTIONS_COMBINED,
        )

    def test_tff_dealer_category_is_distinct_from_disaggregated_categories(self):
        with self.assertRaises(ContractValidationError):
            make_observation(cohort=Cohort.DEALER_INTERMEDIARY)

    def test_legacy_cannot_use_disaggregated_managed_money_cohort(self):
        with self.assertRaises(ContractValidationError):
            make_observation(report_family=ReportFamily.LEGACY)

    def test_bpr_uses_aggregate_bank_cohort_and_not_cot_layout(self):
        observation = make_observation(
            dataset_id="CFTC_BPR_GOLD",
            report_family=ReportFamily.BPR,
            cohort=Cohort.US_BANKS,
            position_scope=PositionScope.NOT_APPLICABLE,
            report_layout=ReportLayout.NOT_APPLICABLE,
        )
        self.assertEqual(observation.cohort, Cohort.US_BANKS)

    def test_bpr_rejects_individual_or_cot_cohort_labels(self):
        with self.assertRaises(ContractValidationError):
            make_observation(
                report_family=ReportFamily.BPR,
                cohort=Cohort.DEALER_INTERMEDIARY,
                position_scope=PositionScope.NOT_APPLICABLE,
                report_layout=ReportLayout.NOT_APPLICABLE,
            )

    def test_bpr_cannot_be_mislabelled_as_futures_only(self):
        with self.assertRaises(ContractValidationError):
            make_observation(
                report_family=ReportFamily.BPR,
                cohort=Cohort.US_BANKS,
                position_scope=PositionScope.FUTURES_ONLY,
                report_layout=ReportLayout.NOT_APPLICABLE,
            )

    def test_timestamps_must_be_timezone_aware(self):
        with self.assertRaises(ContractValidationError):
            make_observation(published_at=datetime(2026, 11, 27, 20, 30))

    def test_retrieval_cannot_precede_publication(self):
        with self.assertRaises(ContractValidationError):
            make_observation(retrieved_at=datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc))

    def test_report_date_must_be_a_date_not_a_datetime(self):
        with self.assertRaises(ContractValidationError):
            make_observation(report_date=datetime(2026, 11, 24, tzinfo=timezone.utc))

    def test_payload_hash_must_be_sha256_hex(self):
        with self.assertRaises(ContractValidationError):
            make_observation(raw_payload_hash="not-a-hash")

    def test_provenance_must_be_https(self):
        with self.assertRaises(ContractValidationError):
            make_observation(provenance_uri="http://example.com/report")

    def test_reviewed_mapping_requires_mapping_version(self):
        with self.assertRaises(ContractValidationError):
            make_observation(mapping_version=None)

    def test_unmapped_observation_cannot_claim_mapping_version(self):
        with self.assertRaises(ContractValidationError):
            make_observation(
                mapping_status=MappingStatus.UNMAPPED,
                mapping_version="unverified-v1",
                quality_status=QualityStatus.UNMAPPED,
            )

    def test_unmapped_observation_is_never_point_in_time_eligible(self):
        observation = make_observation(
            mapping_status=MappingStatus.UNMAPPED,
            mapping_version=None,
            quality_status=QualityStatus.UNMAPPED,
        )
        result = point_in_time_eligibility(
            observation, datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.UNMAPPED)

    def test_tuesday_report_is_not_available_before_friday_publication(self):
        result = point_in_time_eligibility(
            make_observation(),
            datetime(2026, 11, 27, 20, 29, tzinfo=timezone.utc),
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.NOT_YET_PUBLISHED)

    def test_published_but_not_yet_retrieved_data_is_not_available(self):
        result = point_in_time_eligibility(
            make_observation(),
            datetime(2026, 11, 27, 20, 45, tzinfo=timezone.utc),
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.NOT_YET_INGESTED)

    def test_future_source_revision_is_not_visible_to_earlier_decision(self):
        observation = make_observation(
            source_updated_at=datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc)
        )
        result = point_in_time_eligibility(
            observation,
            datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc),
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.REVISION_PENDING)

    def test_stale_observation_fails_closed(self):
        observation = make_observation(quality_status=QualityStatus.STALE)
        result = point_in_time_eligibility(
            observation, datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.STALE)

    def test_conflicted_observation_fails_closed(self):
        observation = make_observation(quality_status=QualityStatus.CONFLICTED)
        result = point_in_time_eligibility(
            observation, datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.CONFLICTED)

    def test_valid_published_and_retrieved_observation_is_eligible_as_evidence(self):
        result = point_in_time_eligibility(
            make_observation(),
            datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.AVAILABLE)


    def test_timezone_offsets_compare_as_the_same_instant(self):
        result = point_in_time_eligibility(
            make_observation(),
            datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc).astimezone(
                timezone(timedelta(hours=2))
            ),
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.AVAILABLE)

    def test_source_revision_at_decision_boundary_is_available(self):
        boundary = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)
        observation = make_observation(source_updated_at=boundary)
        result = point_in_time_eligibility(
            observation,
            datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc).astimezone(
                __import__("datetime").timezone(__import__("datetime").timedelta(hours=2))
            ),
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.AVAILABLE)


    def test_malformed_observation_fails_closed(self):
        observation = make_observation(quality_status=QualityStatus.MALFORMED)
        result = point_in_time_eligibility(
            observation, datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.MALFORMED)

    def test_revision_pending_observation_fails_closed(self):
        observation = make_observation(quality_status=QualityStatus.REVISION_PENDING)
        result = point_in_time_eligibility(
            observation, datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(result.eligible)
        self.assertEqual(result.status, EligibilityStatus.REVISION_PENDING)


if __name__ == "__main__":
    unittest.main()
