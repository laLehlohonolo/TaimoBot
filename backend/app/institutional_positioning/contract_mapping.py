"""Reviewed COMEX contract identity mappings; deliberately separate from spot/CFD.

This first slice defines immutable mapping records and fail-closed resolution.
It does not ingest COT data, roll futures, price contracts, create signals or
authorize orders. Proposed mappings are not usable until two-person approval.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from urllib.parse import urlparse


class ContractMappingError(ValueError):
    """Raised when a contract mapping violates its evidence or review contract."""


class MappingReviewStatus(str, Enum):
    PROPOSED = "PROPOSED"
    VERIFIED = "VERIFIED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RETIRED = "RETIRED"


class SettlementMethod(str, Enum):
    PHYSICAL = "PHYSICAL"
    CASH = "CASH"


class TradingTerminationRule(str, Enum):
    THIRD_LAST_BUSINESS_DAY_OF_DELIVERY_MONTH = (
        "THIRD_LAST_BUSINESS_DAY_OF_DELIVERY_MONTH"
    )


@dataclass(frozen=True)
class MappingEvidence:
    publisher: str
    document_title: str
    source_uri: str
    observed_at: datetime

    def __post_init__(self):
        for name in ("publisher", "document_title", "source_uri"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ContractMappingError(name + " must be non-empty.")
        if not isinstance(self.observed_at, datetime):
            raise ContractMappingError("observed_at must be a datetime.")
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ContractMappingError("observed_at must be timezone-aware.")
        parsed = urlparse(self.source_uri)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ContractMappingError("Evidence URI must be absolute HTTPS.")


@dataclass(frozen=True)
class ContractIdentityMapping:
    mapping_id: str
    mapping_version: str
    cftc_contract_market_code: str
    exchange: str
    exchange_product_code: str
    canonical_instrument_id: str
    instrument_name: str
    contract_size_troy_ounces: Decimal
    quote_currency: str
    quote_unit: str
    settlement_method: SettlementMethod
    rulebook_chapter: str
    trading_termination_rule: TradingTerminationRule
    valid_from: date | None
    valid_until: date | None
    status: MappingReviewStatus
    evidence: tuple[MappingEvidence, ...]
    verified_by: str | None = None
    approved_by: str | None = None

    def __post_init__(self):
        required = (
            "mapping_id", "mapping_version", "cftc_contract_market_code",
            "exchange", "exchange_product_code", "canonical_instrument_id",
            "instrument_name", "quote_currency", "quote_unit", "rulebook_chapter",
        )
        for name in required:
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ContractMappingError(name + " must be non-empty.")

        if not self.cftc_contract_market_code.isdigit():
            raise ContractMappingError("CFTC contract market code must be numeric.")
        if self.canonical_instrument_id.upper() == "XAUUSD":
            raise ContractMappingError(
                "COMEX futures cannot be mapped directly to XAUUSD spot/CFD."
            )
        if self.exchange != "COMEX":
            raise ContractMappingError("This mapping slice only supports COMEX.")
        if not isinstance(self.contract_size_troy_ounces, Decimal):
            raise ContractMappingError("Contract size must use Decimal.")
        if self.contract_size_troy_ounces <= 0:
            raise ContractMappingError("Contract size must be positive.")
        if not isinstance(self.settlement_method, SettlementMethod):
            raise ContractMappingError("settlement_method is invalid.")
        if not isinstance(self.trading_termination_rule, TradingTerminationRule):
            raise ContractMappingError("trading_termination_rule is invalid.")
        if not isinstance(self.status, MappingReviewStatus):
            raise ContractMappingError("status is invalid.")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise ContractMappingError("At least one immutable evidence reference is required.")
        if any(not isinstance(item, MappingEvidence) for item in self.evidence):
            raise ContractMappingError("evidence entries must be MappingEvidence records.")

        if self.valid_from is not None and (
            isinstance(self.valid_from, datetime) or not isinstance(self.valid_from, date)
        ):
            raise ContractMappingError("valid_from must be a date.")
        if self.valid_until is not None and (
            isinstance(self.valid_until, datetime) or not isinstance(self.valid_until, date)
        ):
            raise ContractMappingError("valid_until must be a date.")
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ContractMappingError("valid_until cannot precede valid_from.")

        if self.status is MappingReviewStatus.APPROVED:
            if self.valid_from is None:
                raise ContractMappingError("Approved mappings require valid_from.")
            if not self.verified_by or not self.approved_by:
                raise ContractMappingError("Approval requires verifier and approver.")
            if self.verified_by == self.approved_by:
                raise ContractMappingError("Verifier and approver must be different people.")
        elif self.approved_by is not None:
            raise ContractMappingError("Only approved mappings may name an approver.")

        if self.status in (MappingReviewStatus.VERIFIED, MappingReviewStatus.APPROVED):
            if not self.verified_by:
                raise ContractMappingError("Verified mappings require verified_by.")


@dataclass(frozen=True)
class MappingResolution:
    eligible: bool
    mapping: ContractIdentityMapping | None
    reason: str


class ContractMappingRegistry:
    """In-memory resolver; callers must supply explicitly reviewed records."""

    def __init__(self, mappings=()):
        self._mappings = tuple(mappings)
        if any(not isinstance(item, ContractIdentityMapping) for item in self._mappings):
            raise ContractMappingError("Registry entries must be contract mappings.")

    def resolve_cftc_code(self, cftc_code: str, as_of: date) -> MappingResolution:
        if not isinstance(as_of, date) or isinstance(as_of, datetime):
            raise ContractMappingError("as_of must be a calendar date.")
        candidates = [
            item for item in self._mappings
            if item.cftc_contract_market_code == cftc_code
            and item.status is MappingReviewStatus.APPROVED
            and item.valid_from is not None
            and item.valid_from <= as_of
            and (item.valid_until is None or as_of <= item.valid_until)
        ]
        if len(candidates) == 1:
            return MappingResolution(True, candidates[0], "One approved mapping is effective.")
        if len(candidates) > 1:
            return MappingResolution(False, None, "Conflicting approved mappings; fail closed.")
        return MappingResolution(False, None, "No approved mapping is effective for this date.")


def proposed_comex_gold_gc_mapping() -> ContractIdentityMapping:
    """Return a sourced proposal, not an approved or execution-usable mapping."""
    return ContractIdentityMapping(
        mapping_id="cftc-088691-comex-gc",
        mapping_version="proposal-1",
        cftc_contract_market_code="088691",
        exchange="COMEX",
        exchange_product_code="GC",
        canonical_instrument_id="COMEX:GC",
        instrument_name="COMEX Gold Futures",
        contract_size_troy_ounces=Decimal("100"),
        quote_currency="USD",
        quote_unit="troy_ounce",
        settlement_method=SettlementMethod.PHYSICAL,
        rulebook_chapter="113",
        trading_termination_rule=(
            TradingTerminationRule.THIRD_LAST_BUSINESS_DAY_OF_DELIVERY_MONTH
        ),
        valid_from=None,
        valid_until=None,
        status=MappingReviewStatus.PROPOSED,
        evidence=(
            MappingEvidence(
                publisher="U.S. Commodity Futures Trading Commission",
                document_title="CFTC Commitments of Traders — Gold, contract market code 088691",
                source_uri=(
                    "https://www.cftc.gov/sites/default/files/files/dea/cotarchives/"
                    "2026/futures/other_sf090826.htm"
                ),
                observed_at=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
            ),
            MappingEvidence(
                publisher="CME Group",
                document_title="Gold Futures Contract Specifications",
                source_uri="https://www.cmegroup.com/markets/metals/precious/gold/specs",
                observed_at=datetime(2026, 11, 30, 12, 0).astimezone(),
            ),
        ),
    )
