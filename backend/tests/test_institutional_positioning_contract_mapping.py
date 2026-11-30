import unittest
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

from app.institutional_positioning.contract_mapping import (
    ContractIdentityMapping,
    ContractMappingError,
    ContractMappingRegistry,
    MappingReviewStatus,
    SettlementMethod,
    TradingTerminationRule,
    proposed_comex_gold_gc_mapping,
)


def approved_mapping(**overrides):
    proposal = proposed_comex_gold_gc_mapping()
    values = {
        field: getattr(proposal, field)
        for field in proposal.__dataclass_fields__
    }
    values.update({
        "mapping_version": "comex-gc-reviewed-v1",
        "valid_from": date(2026, 11, 30),
        "status": MappingReviewStatus.APPROVED,
        "verified_by": "source-reviewer",
        "approved_by": "independent-approver",
    })
    values.update(overrides)
    return ContractIdentityMapping(**values)


class ComexContractMappingTests(unittest.TestCase):
    def test_proposal_identifies_comex_gc_not_xauusd(self):
        item = proposed_comex_gold_gc_mapping()
        self.assertEqual(item.cftc_contract_market_code, "088691")
        self.assertEqual(item.exchange_product_code, "GC")
        self.assertEqual(item.canonical_instrument_id, "COMEX:GC")
        self.assertNotEqual(item.canonical_instrument_id, "XAUUSD")

    def test_proposal_is_not_approved_or_effective(self):
        item = proposed_comex_gold_gc_mapping()
        self.assertEqual(item.status, MappingReviewStatus.PROPOSED)
        self.assertIsNone(item.valid_from)
        result = ContractMappingRegistry([item]).resolve_cftc_code(
            "088691", date(2026, 12, 1)
        )
        self.assertFalse(result.eligible)

    def test_official_evidence_references_are_retained(self):
        item = proposed_comex_gold_gc_mapping()
        self.assertEqual(len(item.evidence), 2)
        self.assertTrue(all(x.source_uri.startswith("https://") for x in item.evidence))

    def test_contract_size_is_100_troy_ounces(self):
        self.assertEqual(
            proposed_comex_gold_gc_mapping().contract_size_troy_ounces,
            Decimal("100"),
        )

    def test_gc_is_physical_settlement(self):
        self.assertEqual(
            proposed_comex_gold_gc_mapping().settlement_method,
            SettlementMethod.PHYSICAL,
        )

    def test_gc_uses_rulebook_chapter_113(self):
        self.assertEqual(proposed_comex_gold_gc_mapping().rulebook_chapter, "113")

    def test_gc_termination_rule_is_explicit(self):
        self.assertEqual(
            proposed_comex_gold_gc_mapping().trading_termination_rule,
            TradingTerminationRule.THIRD_LAST_BUSINESS_DAY_OF_DELIVERY_MONTH,
        )

    def test_xauusd_direct_mapping_is_rejected(self):
        item = proposed_comex_gold_gc_mapping()
        with self.assertRaises(ContractMappingError):
            replace(item, canonical_instrument_id="XAUUSD")

    def test_non_comex_exchange_is_rejected(self):
        with self.assertRaises(ContractMappingError):
            replace(proposed_comex_gold_gc_mapping(), exchange="NYMEX")

    def test_non_numeric_cftc_code_is_rejected(self):
        with self.assertRaises(ContractMappingError):
            replace(proposed_comex_gold_gc_mapping(), cftc_contract_market_code="GC")

    def test_non_decimal_contract_size_is_rejected(self):
        with self.assertRaises(ContractMappingError):
            replace(proposed_comex_gold_gc_mapping(), contract_size_troy_ounces=100.0)

    def test_zero_contract_size_is_rejected(self):
        with self.assertRaises(ContractMappingError):
            replace(proposed_comex_gold_gc_mapping(), contract_size_troy_ounces=Decimal("0"))

    def test_evidence_requires_https(self):
        item = proposed_comex_gold_gc_mapping()
        with self.assertRaises(ContractMappingError):
            bad = replace(item.evidence[0], source_uri="http://example.com/source")
            replace(item, evidence=(bad, item.evidence[1]))

    def test_evidence_requires_timezone_aware_observed_at(self):
        item = proposed_comex_gold_gc_mapping()
        with self.assertRaises(ContractMappingError):
            bad = replace(item.evidence[0], observed_at=datetime(2026, 11, 30, 12, 0))
            replace(item, evidence=(bad, item.evidence[1]))

    def test_approved_mapping_requires_effective_start_date(self):
        with self.assertRaises(ContractMappingError):
            approved_mapping(valid_from=None)

    def test_approved_mapping_requires_verifier_and_approver(self):
        with self.assertRaises(ContractMappingError):
            approved_mapping(approved_by=None)

    def test_verifier_cannot_approve_same_mapping(self):
        with self.assertRaises(ContractMappingError):
            approved_mapping(approved_by="source-reviewer")

    def test_verified_mapping_requires_verifier(self):
        with self.assertRaises(ContractMappingError):
            replace(
                proposed_comex_gold_gc_mapping(),
                status=MappingReviewStatus.VERIFIED,
                verified_by=None,
            )

    def test_unapproved_mapping_cannot_name_approver(self):
        with self.assertRaises(ContractMappingError):
            replace(proposed_comex_gold_gc_mapping(), approved_by="admin")

    def test_valid_approved_mapping_resolves_on_effective_date(self):
        item = approved_mapping()
        result = ContractMappingRegistry([item]).resolve_cftc_code(
            "088691", date(2026, 11, 30)
        )
        self.assertTrue(result.eligible)
        self.assertIs(result.mapping, item)

    def test_mapping_does_not_resolve_before_effective_date(self):
        result = ContractMappingRegistry([approved_mapping()]).resolve_cftc_code(
            "088691", date(2026, 11, 29)
        )
        self.assertFalse(result.eligible)

    def test_mapping_does_not_resolve_after_expiry(self):
        item = approved_mapping(valid_until=date(2026, 12, 31))
        result = ContractMappingRegistry([item]).resolve_cftc_code(
            "088691", date(2027, 1, 1)
        )
        self.assertFalse(result.eligible)

    def test_conflicting_approved_mappings_fail_closed(self):
        first = approved_mapping()
        second = approved_mapping(mapping_version="comex-gc-reviewed-v2")
        result = ContractMappingRegistry([first, second]).resolve_cftc_code(
            "088691", date(2026, 12, 1)
        )
        self.assertFalse(result.eligible)
        self.assertIsNone(result.mapping)

    def test_rejected_mapping_never_resolves(self):
        item = approved_mapping(status=MappingReviewStatus.REJECTED, approved_by=None)
        result = ContractMappingRegistry([item]).resolve_cftc_code(
            "088691", date(2026, 12, 1)
        )
        self.assertFalse(result.eligible)

    def test_invalid_as_of_type_is_rejected(self):
        with self.assertRaises(ContractMappingError):
            ContractMappingRegistry().resolve_cftc_code(
                "088691", datetime(2026, 12, 1, tzinfo=timezone.utc)
            )


if __name__ == "__main__":
    unittest.main()
