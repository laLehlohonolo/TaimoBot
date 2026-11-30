"""Typed, fail-closed contracts for CFTC COT and Bank Participation observations.

This module defines immutable source records and point-in-time eligibility only.
It does not ingest data, infer missing publication times, calculate trade signals,
or authorize execution.
"""
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
import re
from urllib.parse import urlparse


class ContractValidationError(ValueError):
    """Raised when an external positioning observation violates its contract."""


class ReportFamily(str, Enum):
    LEGACY = "LEGACY"
    DISAGGREGATED = "DISAGGREGATED"
    TFF = "TFF"
    BPR = "BPR"


class PositionScope(str, Enum):
    FUTURES_ONLY = "FUTURES_ONLY"
    FUTURES_AND_OPTIONS_COMBINED = "FUTURES_AND_OPTIONS_COMBINED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ReportLayout(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Cohort(str, Enum):
    COMMERCIAL = "COMMERCIAL"
    NONCOMMERCIAL = "NONCOMMERCIAL"
    NONREPORTABLE = "NONREPORTABLE"
    PRODUCER_MERCHANT_PROCESSOR_USER = "PRODUCER_MERCHANT_PROCESSOR_USER"
    SWAP_DEALERS = "SWAP_DEALERS"
    MANAGED_MONEY = "MANAGED_MONEY"
    OTHER_REPORTABLES = "OTHER_REPORTABLES"
    DEALER_INTERMEDIARY = "DEALER_INTERMEDIARY"
    ASSET_MANAGER_INSTITUTIONAL = "ASSET_MANAGER_INSTITUTIONAL"
    LEVERAGED_FUNDS = "LEVERAGED_FUNDS"
    US_BANKS = "US_BANKS"
    NON_US_BANKS = "NON_US_BANKS"


class QualityStatus(str, Enum):
    VALID = "VALID"
    STALE = "STALE"
    MALFORMED = "MALFORMED"
    UNMAPPED = "UNMAPPED"
    CONFLICTED = "CONFLICTED"
    REVISION_PENDING = "REVISION_PENDING"


class MappingStatus(str, Enum):
    REVIEWED = "REVIEWED"
    UNMAPPED = "UNMAPPED"


class EligibilityStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    NOT_YET_PUBLISHED = "NOT_YET_PUBLISHED"
    NOT_YET_INGESTED = "NOT_YET_INGESTED"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    UNMAPPED = "UNMAPPED"
    CONFLICTED = "CONFLICTED"
    REVISION_PENDING = "REVISION_PENDING"
    MALFORMED = "MALFORMED"


_FAMILY_COHORTS = {
    ReportFamily.LEGACY: {
        Cohort.COMMERCIAL, Cohort.NONCOMMERCIAL, Cohort.NONREPORTABLE,
    },
    ReportFamily.DISAGGREGATED: {
        Cohort.PRODUCER_MERCHANT_PROCESSOR_USER, Cohort.SWAP_DEALERS,
        Cohort.MANAGED_MONEY, Cohort.OTHER_REPORTABLES,
    },
    ReportFamily.TFF: {
        Cohort.DEALER_INTERMEDIARY, Cohort.ASSET_MANAGER_INSTITUTIONAL,
        Cohort.LEVERAGED_FUNDS, Cohort.OTHER_REPORTABLES,
    },
    ReportFamily.BPR: {Cohort.US_BANKS, Cohort.NON_US_BANKS},
}

_SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


def _require_text(name, value, maximum=2048):
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(name + " must be a non-empty string.")
    if len(value) > maximum:
        raise ContractValidationError(name + " exceeds the maximum length.")
    return value.strip()


def _require_aware_datetime(name, value):
    if not isinstance(value, datetime):
        raise ContractValidationError(name + " must be a datetime.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ContractValidationError(name + " must be timezone-aware.")
    return value


@dataclass(frozen=True)
class PositioningObservation:
    """One immutable, provenance-preserving CFTC report/cohort observation."""

    source_id: str
    dataset_id: str
    source_record_id: str | None
    contract_market_code: str
    contract_name: str
    report_family: ReportFamily
    cohort: Cohort
    position_scope: PositionScope
    report_layout: ReportLayout
    report_date: date
    published_at: datetime
    retrieved_at: datetime
    source_updated_at: datetime | None
    schema_version: str
    raw_payload_hash: str
    mapping_status: MappingStatus
    mapping_version: str | None
    quality_status: QualityStatus
    provenance_uri: str
    license_notes: str

    def __post_init__(self):
        for name in (
            "source_id", "dataset_id", "contract_market_code",
            "contract_name", "schema_version", "license_notes",
        ):
            _require_text(name, getattr(self, name), 512)

        if self.source_record_id is not None:
            _require_text("source_record_id", self.source_record_id, 512)

        if not isinstance(self.report_family, ReportFamily):
            raise ContractValidationError("report_family is not a supported ReportFamily.")
        if not isinstance(self.cohort, Cohort):
            raise ContractValidationError("cohort is not a supported Cohort.")
        if self.cohort not in _FAMILY_COHORTS[self.report_family]:
            raise ContractValidationError(
                "cohort does not belong to the selected report family."
            )

        if not isinstance(self.position_scope, PositionScope):
            raise ContractValidationError("position_scope is invalid.")
        if not isinstance(self.report_layout, ReportLayout):
            raise ContractValidationError("report_layout is invalid.")

        if self.report_family is ReportFamily.BPR:
            if self.position_scope is not PositionScope.NOT_APPLICABLE:
                raise ContractValidationError("BPR must not be labelled as a COT futures scope.")
            if self.report_layout is not ReportLayout.NOT_APPLICABLE:
                raise ContractValidationError("BPR must not be labelled as a COT long/short layout.")
        else:
            if self.position_scope is PositionScope.NOT_APPLICABLE:
                raise ContractValidationError("COT observations require an explicit position scope.")
            if self.report_layout is ReportLayout.NOT_APPLICABLE:
                raise ContractValidationError("COT observations require a long or short report layout.")

        if isinstance(self.report_date, datetime) or not isinstance(self.report_date, date):
            raise ContractValidationError("report_date must be a calendar date, not a timestamp.")

        published = _require_aware_datetime("published_at", self.published_at)
        retrieved = _require_aware_datetime("retrieved_at", self.retrieved_at)
        if retrieved < published:
            raise ContractValidationError("retrieved_at cannot precede published_at.")

        if self.source_updated_at is not None:
            updated = _require_aware_datetime("source_updated_at", self.source_updated_at)
            if updated < published:
                raise ContractValidationError("source_updated_at cannot precede published_at.")

        if not isinstance(self.mapping_status, MappingStatus):
            raise ContractValidationError("mapping_status is invalid.")
        if not isinstance(self.quality_status, QualityStatus):
            raise ContractValidationError("quality_status is invalid.")

        if self.mapping_status is MappingStatus.REVIEWED:
            _require_text("mapping_version", self.mapping_version, 128)
            if self.quality_status is QualityStatus.UNMAPPED:
                raise ContractValidationError("A reviewed mapping cannot have UNMAPPED quality.")
        else:
            if self.mapping_version is not None:
                raise ContractValidationError("Unmapped observations cannot claim a mapping version.")
            if self.quality_status is not QualityStatus.UNMAPPED:
                raise ContractValidationError("Unmapped observations must have UNMAPPED quality.")

        if not isinstance(self.raw_payload_hash, str) or not _SHA256_PATTERN.fullmatch(self.raw_payload_hash):
            raise ContractValidationError("raw_payload_hash must be a 64-character SHA-256 hex digest.")

        _require_text("provenance_uri", self.provenance_uri, 2048)
        parsed = urlparse(self.provenance_uri)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ContractValidationError("provenance_uri must be an absolute HTTPS URL.")


@dataclass(frozen=True)
class PointInTimeEligibility:
    eligible: bool
    status: EligibilityStatus
    reason: str


def point_in_time_eligibility(
    observation: PositioningObservation,
    decision_at: datetime,
) -> PointInTimeEligibility:
    """Determine whether this exact source version was usable at decision_at.

    Both official publication and TaimoBot retrieval must have occurred by the
    decision timestamp. A later source revision is not retroactively visible.
    """
    decision = _require_aware_datetime("decision_at", decision_at)

    if observation.published_at > decision:
        return PointInTimeEligibility(
            False, EligibilityStatus.NOT_YET_PUBLISHED,
            "The source had not published this observation at the decision time.",
        )

    if observation.retrieved_at > decision:
        return PointInTimeEligibility(
            False, EligibilityStatus.NOT_YET_INGESTED,
            "TaimoBot had not retrieved this observation at the decision time.",
        )

    if observation.source_updated_at is not None and observation.source_updated_at > decision:
        return PointInTimeEligibility(
            False, EligibilityStatus.REVISION_PENDING,
            "This source version was updated after the decision time.",
        )

    status_map = {
        QualityStatus.STALE: (EligibilityStatus.STALE, "The observation is marked stale."),
        QualityStatus.MALFORMED: (EligibilityStatus.MALFORMED, "The observation is malformed."),
        QualityStatus.UNMAPPED: (EligibilityStatus.UNMAPPED, "The contract mapping is not reviewed."),
        QualityStatus.CONFLICTED: (EligibilityStatus.CONFLICTED, "The source observation is conflicted."),
        QualityStatus.REVISION_PENDING: (
            EligibilityStatus.REVISION_PENDING,
            "The observation is awaiting source revision review.",
        ),
    }
    if observation.quality_status in status_map:
        status, reason = status_map[observation.quality_status]
        return PointInTimeEligibility(False, status, reason)

    if observation.mapping_status is not MappingStatus.REVIEWED:
        return PointInTimeEligibility(
            False, EligibilityStatus.UNMAPPED,
            "A reviewed contract mapping is required.",
        )

    return PointInTimeEligibility(
        True, EligibilityStatus.AVAILABLE,
        "Published, retrieved, quality-checked and mapped by the decision time.",
    )
