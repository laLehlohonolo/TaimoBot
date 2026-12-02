# Market ingestion audit ledger

## Purpose

Every successful Deriv candle persistence batch writes one immutable row to
`market_ingestion_sync_audit`. The row captures the instrument, timeframe,
operator identity (when supplied), received/inserted/duplicate counts, and a
SHA-256 digest of the normalized batch payload.

## Interpretation

The digest is an integrity fingerprint for the batch presented to the storage
layer. It does **not** independently authenticate the upstream provider, prove
that the provider's market data is correct, or establish that a candle is
eligible for strategy research.

The ledger therefore records
`UNVERIFIED_TRANSPORT_SOURCE`. Existing market observations remain
`UNVERIFIED_EXTERNAL_INPUT`, and no backtest, strategy promotion, signal,
order, or live-execution gate is opened by this audit record.

## Operational access

The history is exposed through the admin-only
`GET /admin/market-observations/sync-audit` endpoint. The response is
read-only and bounded to at most 500 records per request.

The database enforces append-only behavior with SQLite triggers. Corrections
must be represented by new evidence and a new ingestion event, not by
rewriting the historical audit row.

## Next verification gates

Before market observations can be trusted for research, a future provider adapter
must independently establish authenticated provider identity, bind credentials
to the configured provider account, validate the provider's instrument
catalogue and contract metadata, enforce timestamp freshness and monotonicity,
and retain the raw response or a verifiable response reference. These checks
must be tested against malformed, stale, replayed, out-of-order, and
cross-instrument payloads.

Until those controls exist and are independently reviewed, this ledger is
operational traceability only. It must not be used as a substitute for provider
authentication or market-data quality validation.
