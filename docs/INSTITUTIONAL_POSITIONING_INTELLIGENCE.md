# Institutional Positioning Intelligence — Data Contract

**Status:** specification only; research-only; disabled by default  
**Issue:** [#11 — Build institutional positioning and COT intelligence engine](https://github.com/laLehlohonolo/TaimoBot/issues/11)  
**Branch:** `feature/institutional-positioning-data-contract`

## 1. Purpose and non-goals

This specification defines how TaimoBot may ingest and interpret public CFTC Commitments of Traders (COT) and Bank Participation Report (BPR) data alongside separately sourced market observations.

The first implementation is an explainable research and risk-context service. It is not an order-flow feed, an individual-bank tracker, a trade-entry generator, or an execution authorization service.

The service must be able to return `UNAVAILABLE`, `STALE`, `UNMAPPED`, or `CONFLICTED`. Missing data must never be silently imputed into a bullish or bearish conclusion.

## 2. Authoritative sources and publication cadence

### CFTC Commitments of Traders (COT)

Primary source: https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm  
Release schedule: https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm  
Public Reporting Environment: https://publicreporting.cftc.gov/stories/s/r4w3-av2u

COT reports describe positions as of the reporting Tuesday. They are generally published on Friday at 3:30 p.m. US Eastern Time. Federal holidays and CFTC schedule changes can delay publication. The actual publication timestamp must be captured from the source/release record; do not infer it from a normal weekly cadence.

Keep report families and formats distinct:
- Legacy: commercial and non-commercial categories.
- Disaggregated: Producer/Merchant/Processor/User, Swap Dealers, Managed Money, Other Reportables; relevant physical commodity markets including metals.
- Traders in Financial Futures (TFF): Dealer/Intermediary, Asset Manager/Institutional, Leveraged Funds, Other Reportables; financial contracts.
- Futures-only and futures-and-options-combined are different datasets and must never be merged as if equivalent.
- Short and long report formats have different fields; preserve source format and schema version.

CFTC classifications reflect trader business-purpose classifications based on information supplied to the CFTC. They do not disclose an individual trader's identity, motivation, or whether a particular position is a proprietary directional bet. In particular, TFF Dealer/Intermediary is not a synonym for "banks' proprietary positions."

### CFTC Bank Participation Report (BPR)

Primary source: https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm  
Explanatory notes: https://www.cftc.gov/MarketReports/BankParticipationReports/ExplanatoryNotes/index.htm  
Release schedule: https://www.cftc.gov/MarketReports/BankParticipationReports/ReleaseSchedule/index.htm

BPR reports aggregate positions of reportable US and non-US commercial banks. It is monthly, typically based on the first Tuesday of the month and published the first Friday after 3:30 p.m. Eastern Time. If the first Tuesday is a federal holiday, the reporting and publication dates shift according to CFTC guidance.

BPR is not a bank-by-bank disclosure. Its historical public archive is limited (CFTC explanatory notes currently state 25 months). Store source snapshots lawfully obtained and retain the original retrieval and publication metadata; do not imply that the CFTC provides an unlimited historical BPR archive.

### Separate market context

Price, volume, volatility, bid/ask spread, USD measures, yields/real yields, and macro calendar/release data are separate provider observations. Each requires its own source, licensing/provenance, timestamp, freshness and validation contract. Do not represent any of these as CFTC data.

## 3. Instrument and contract mapping

A CFTC futures contract is not automatically the same instrument as a broker's spot/CFD symbol.

For every mapping, persist:
- CFTC contract market code and exact source contract name;
- exchange and contract family;
- futures-only or futures-and-options-combined designation;
- underlying asset and quote currency;
- contract multiplier and units, where verified;
- expiry/roll convention and active/expired status;
- broker/provider symbol and instrument type (spot, CFD, future, option);
- mapping source, reviewer, verification timestamp and mapping version;
- basis/roll caveats and known coverage gaps.

**XAUUSD is not COMEX Gold futures.** A COMEX Gold positioning series may be useful context for XAUUSD, but it must be labelled as a related futures proxy, not a direct spot/CFD position measure. No automatic mapping based solely on a similar name or underlying asset is permitted. Unreviewed or expired mappings return `UNMAPPED` and cannot influence a signal.

## 4. Observation record contract

Every raw observation must retain, at minimum:

| Field | Meaning |
|---|---|
| `source_id` | Stable source/provider identifier |
| `dataset_id` | COT family/format or BPR dataset |
| `source_record_id` | Source row/report identity, where available |
| `contract_market_code` | Exact CFTC market code |
| `contract_name` | Exact source contract name |
| `report_date` | Position as-of/reporting date |
| `published_at` | Actual source publication timestamp, timezone-aware |
| `retrieved_at` | TaimoBot retrieval timestamp, timezone-aware |
| `source_updated_at` | Source revision/update timestamp, if provided |
| `schema_version` | Parser/source schema version |
| `report_format` | Futures-only / combined; short / long where applicable |
| `raw_payload_hash` | Hash of retained source payload |
| `mapping_version` | Reviewed contract mapping used |
| `quality_status` | VALID / STALE / MALFORMED / UNMAPPED / CONFLICTED |
| `provenance_uri` | Source page or dataset endpoint |
| `license_notes` | Source terms and permitted use |

Store raw source snapshots or immutable normalized records sufficient to reproduce every derived result. Ingestion must be idempotent. A source revision must create a traceable revision record rather than silently overwrite history.

All timestamps are timezone-aware. Store canonical UTC instants and retain the source timezone/offset. Convert to Africa/Johannesburg only for display and schedules.

## 5. Normalization and calculations

Normalize each report family independently. Do not compare category names across report families as though they have identical definitions.

For each supported cohort and contract, calculate only when all required source fields are present and valid:
- net position = long positions minus short positions;
- week/month change with the correct prior observation for that same dataset and cohort;
- net position as a percentage of open interest;
- historical percentile/rank using only observations available at the evaluation timestamp;
- multi-period change/momentum;
- gross long, gross short and spreading positions separately where supplied;
- concentration indicators only when the source format provides the necessary concentration fields.

Never divide by zero or substitute missing open interest. Keep futures-only and combined series separate. For BPR, compare monthly observations with monthly observations; do not manufacture weekly BPR values by interpolation.

A change in category membership, trader classification, reporting population or contract definition can alter week-to-week totals. Flag large discontinuities and classification/membership effects; do not automatically interpret every change as a new directional trade.

## 6. Freshness, revisions and fail-closed behaviour

Freshness thresholds must be dataset-specific and configurable. A weekly COT observation is expected to be older than live quotes; that does not make it a live feed. BPR is monthly and must be evaluated against its own publication cadence.

- A missing expected release is not a zero position.
- A delayed/holiday release is not stale merely because the normal Friday timestamp passed; consult the official release schedule and source.
- A report with an unknown publication timestamp is not eligible for point-in-time backtesting.
- A malformed, unmapped, unexpectedly revised or contradictory observation cannot contribute to a trade-eligible assessment.
- If source coverage or data quality is insufficient, return a reason-coded unavailable state.
- Never fill gaps by forward-filling positions, interpolating BPR, or guessing a contract mapping.

Suggested top-level states: `AVAILABLE`, `STALE`, `UNAVAILABLE`, `UNMAPPED`, `CONFLICTED`, `REVISION_PENDING`.

## 7. Point-in-time integrity and backtesting

For any historical decision timestamp, only use a report whose actual publication timestamp is less than or equal to that decision timestamp. The report's Tuesday as-of date is not its availability time.

Retain both `report_date` and `published_at`. A backtest that uses Tuesday's position data before Friday's publication introduces look-ahead bias and is invalid.

Where historical publication timestamps cannot be verified, exclude those observations from strict point-in-time backtests or mark the affected evaluation as limited. Do not invent historic publication times from a weekly schedule.

Evaluate any future signal influence with walk-forward/out-of-sample testing, a documented baseline, realistic spreads/commissions/swaps, slippage assumptions, sample size, drawdown and regime breakdowns. Report null/insufficient evidence honestly.

## 8. Intelligence Council output

The positioning specialist sends evidence, not orders. Its structured contribution should include:
- instrument/mapping and report family;
- cohort and exact category definition;
- as-of date, published-at time and data freshness;
- normalized metrics and calculation version;
- source links and raw-observation references;
- quality state and limitations;
- bullish, bearish and neutral interpretations where justified;
- evidence against the proposed interpretation;
- confidence with reason, not a fabricated precision score.

The Council must preserve disagreements between COT cohorts, BPR, price action and macro context. It must not blindly average incompatible evidence. A positioning specialist can lower confidence or recommend WAIT/NO-TRADE; it cannot authorize execution, override risk, or reverse a trade automatically.

## 9. Security, visibility and operational boundary

- Research-only and disabled by default.
- Admin-only reports and strategy research; participant endpoints must not expose private cohort analysis, internal strategy details, source code, model parameters or Brain notes.
- Enforce authorization in backend services/routes, not only in the frontend.
- No credentials, broker secrets or personal participant data belong in source observations or reports.
- No broker gateway mounting, live broker connectivity, order routing, real-money operations or production activation in this scope.
- Preserve the existing paper-only boundary and hard 1% combined open-risk ceiling.

## 10. Initial implementation order

1. Define typed source/report/cohort contracts and schema-version handling.
2. Add reviewed CFTC contract mapping records; begin with COMEX Gold as a futures context series and keep XAUUSD explicitly marked as a related spot/CFD proxy only after review.
3. Implement source parsers and fixture-based validation for each report family separately.
4. Add idempotent persistence, revision history and publication-time metadata.
5. Implement reproducible normalization/calculation functions with missing-data and zero-denominator tests.
6. Add point-in-time replay tests proving Tuesday data cannot be used before its Friday publication.
7. Add admin-only read-only reporting behind a disabled feature flag.
8. Only after evidence collection, add Council integration and evaluate whether positioning improves a baseline; do not enable signal influence merely because the calculations work.

## 11. Acceptance checklist

- [ ] CFTC sources and actual publication timestamps are retained.
- [ ] COT families, cohorts and report formats remain distinct.
- [ ] BPR monthly data is never presented as weekly or bank-specific.
- [ ] XAUUSD is never silently equated with COMEX futures.
- [ ] Revisions, holidays, missing reports and schema changes are handled explicitly.
- [ ] Point-in-time replay prevents look-ahead bias.
- [ ] Derived metrics are reproducible from stored source observations.
- [ ] Stale/missing/unmapped/conflicted data returns a safe non-authorizing state.
- [ ] Admin-only access is tested at backend boundaries.
- [ ] No effect on order execution; paper-only and 1% risk ceiling remain enforced.
