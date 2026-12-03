"""Read-only client for Deriv's public market-data WebSocket.

Only active-symbol discovery and historical candle requests are permitted here.
There are deliberately no authorization, proposal, buy, sell, or trading methods.
"""
import asyncio
import hashlib
import json
import math
from uuid import uuid4
from datetime import datetime, timezone

import websockets
from websockets.exceptions import ConnectionClosed

from .deriv_market_data import normalize_active_symbols_response, normalize_deriv_candle
from .instruments import get_instrument
from .market_observation_store import save_market_observation


DERIV_PUBLIC_WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
TIMEFRAME_GRANULARITY_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}
DEFAULT_TIMEOUT_SECONDS = 12


def normalized_candle_batch_digest(candles):
    """Fingerprint the exact normalized candle batch in deterministic order."""
    canonical = json.dumps(
        candles, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_transport_evidence_record(evidence):
    """Reject incomplete or internally inconsistent Deriv transport metadata."""
    required = {
        "provider_id", "endpoint", "request_id", "response_type",
        "request_started_at", "request_sent_at", "response_received_at",
        "response_sha256", "normalized_payload_sha256", "response_bytes", "transport_security",
        "provider_message_signature", "source_authenticity",
    }
    if not isinstance(evidence, dict) or set(evidence) != required:
        raise ValueError("Transport evidence must contain exactly the required fields.")
    if evidence["provider_id"] != "deriv":
        raise ValueError("Transport evidence provider must be Deriv.")
    if evidence["endpoint"] != DERIV_PUBLIC_WS_URL:
        raise ValueError("Transport evidence endpoint is not the configured Deriv public endpoint.")
    request_id = evidence["request_id"]
    if isinstance(request_id, bool) or not isinstance(request_id, int) or request_id not in (1, 2, 3):
        raise ValueError("Transport evidence request_id is invalid.")
    expected_response_type = "active_symbols" if request_id == 1 else "candles"
    if evidence["response_type"] != expected_response_type:
        raise ValueError("Transport evidence request_id does not match its response_type.")
    timestamps = []
    for field in ("request_started_at", "request_sent_at", "response_received_at"):
        value = evidence[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Transport evidence timestamps must be non-empty ISO timestamps.")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Transport evidence timestamp is invalid.") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Transport evidence timestamps must include a timezone.")
        timestamps.append(parsed)
    if not timestamps[0] <= timestamps[1] <= timestamps[2]:
        raise ValueError("Transport evidence timestamps are not monotonic.")
    digest = evidence["response_sha256"]
    if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest.lower()):
        raise ValueError("Transport evidence response digest must be 64 hexadecimal characters.")
    normalized_digest = evidence["normalized_payload_sha256"]
    if request_id == 1:
        if normalized_digest is not None:
            raise ValueError("Active-symbol discovery evidence cannot claim a candle payload digest.")
    elif (
        not isinstance(normalized_digest, str)
        or len(normalized_digest) != 64
        or any(ch not in "0123456789abcdef" for ch in normalized_digest.lower())
    ):
        raise ValueError("Candle transport evidence requires a normalized payload SHA-256 digest.")
    response_bytes = evidence["response_bytes"]
    if isinstance(response_bytes, bool) or not isinstance(response_bytes, int) or response_bytes <= 0:
        raise ValueError("Transport evidence response_bytes must be a positive integer.")
    if evidence["transport_security"] != "WSS_TLS":
        raise ValueError("Transport evidence transport security is not recognized.")
    if evidence["provider_message_signature"] != "NOT_DOCUMENTED":
        raise ValueError("Deriv public-feed signature status must remain NOT_DOCUMENTED.")
    if evidence["source_authenticity"] != "NOT_CRYPTOGRAPHICALLY_VERIFIED":
        raise ValueError("Deriv public-feed source authenticity must remain unverified.")
    return evidence


def validate_transport_evidence_set(evidence_records):
    """Require one complete, ordered symbol-discovery + candle-request evidence set."""
    if not isinstance(evidence_records, list) or len(evidence_records) != 2:
        raise ValueError("A Deriv market sync requires exactly two transport evidence records.")
    for evidence in evidence_records:
        validate_transport_evidence_record(evidence)
    by_request_id = {item["request_id"]: item for item in evidence_records}
    if len(by_request_id) != len(evidence_records):
        raise ValueError("A Deriv market sync cannot contain duplicate request IDs.")
    if 1 not in by_request_id or not ({2, 3} & set(by_request_id)):
        raise ValueError("A Deriv market sync requires active-symbol discovery and one candle response.")
    if len(by_request_id) != 2:
        raise ValueError("A Deriv market sync must contain one symbol and one candle response.")
    active_symbols = by_request_id[1]
    candle_evidence = by_request_id.get(2) or by_request_id.get(3)
    active_received = datetime.fromisoformat(
        active_symbols["response_received_at"].replace("Z", "+00:00")
    )
    candles_started = datetime.fromisoformat(
        candle_evidence["request_started_at"].replace("Z", "+00:00")
    )
    if candles_started < active_received:
        raise ValueError("Deriv candle request must start after active-symbol discovery completes.")
    return evidence_records


class DerivPublicMarketDataClient:
    """Small request/response client restricted to public, read-only data."""

    def __init__(self, timeout=DEFAULT_TIMEOUT_SECONDS):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(float(timeout)) or timeout <= 0:
            raise ValueError("timeout must be a positive number.")
        self.timeout = float(timeout)
        self.transport_evidence = []

    async def _request(self, payload, expected_msg_type, request_id):
        """Retry only transient transport failures within a finite total deadline."""
        loop = asyncio.get_running_loop()
        max_attempts = 3
        backoffs = (0.25, 0.5)
        # Bound WebSocket close-handshake cleanup after a cancelled attempt.
        # asyncio.wait_for waits for cancellation cleanup, so this allowance
        # must be included in the overall retry budget.
        close_timeout = min(1.0, self.timeout)
        total_deadline = (
            loop.time()
            + (self.timeout * max_attempts)
            + (close_timeout * max_attempts)
            + sum(backoffs)
        )
        transient_errors = (
            TimeoutError,
            OSError,
            ConnectionClosed,
        )

        for attempt in range(max_attempts):
            remaining = total_deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("Deriv request exceeded its total retry deadline.")
            try:
                return await asyncio.wait_for(
                    self._request_once(payload, expected_msg_type, request_id),
                    timeout=min(self.timeout, remaining),
                )
            except transient_errors:
                if attempt == max_attempts - 1:
                    raise
                delay = backoffs[attempt]
                remaining = total_deadline - loop.time()
                if remaining <= delay:
                    raise TimeoutError("Deriv request exceeded its total retry deadline.")
                await asyncio.sleep(delay)

        raise TimeoutError("Deriv request exhausted its retry attempts.")

    async def _request_once(self, payload, expected_msg_type, request_id):
        """Open one public socket, issue one read-only request, and close it."""
        request_started_at = datetime.now(timezone.utc).isoformat()
        async with websockets.connect(
            DERIV_PUBLIC_WS_URL,
            open_timeout=self.timeout,
            close_timeout=min(1.0, self.timeout),
            ping_interval=20,
        ) as socket:
            request_sent_at = datetime.now(timezone.utc).isoformat()
            await socket.send(json.dumps({**payload, "req_id": request_id}))
            deadline = asyncio.get_running_loop().time() + self.timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError("Deriv response timed out.")
                raw = await asyncio.wait_for(socket.recv(), timeout=remaining)
                try:
                    response = json.loads(raw)
                except (TypeError, json.JSONDecodeError) as exc:
                    raise ValueError("Deriv returned a malformed JSON response.") from exc
                if not isinstance(response, dict):
                    raise ValueError("Deriv response must be a JSON object.")
                if response.get("req_id") != request_id:
                    continue
                if response.get("error"):
                    error = response["error"]
                    message = error.get("message", "Deriv request failed.") if isinstance(error, dict) else "Deriv request failed."
                    raise RuntimeError(message)
                if response.get("msg_type") != expected_msg_type:
                    raise ValueError("Deriv returned an unexpected response type.")
                raw_bytes = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
                self.transport_evidence.append({
                    "provider_id": "deriv",
                    "endpoint": DERIV_PUBLIC_WS_URL,
                    "request_id": request_id,
                    "response_type": expected_msg_type,
                    "request_started_at": request_started_at,
                    "request_sent_at": request_sent_at,
                    "response_received_at": datetime.now(timezone.utc).isoformat(),
                    "response_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                    "normalized_payload_sha256": None,
                    "response_bytes": len(raw_bytes),
                    "transport_security": "WSS_TLS",
                    "provider_message_signature": "NOT_DOCUMENTED",
                    "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
                })
                return response

    async def discover_synthetic_symbols(self):
        """Fetch active provider symbols and retain only Taimo's known synthetics."""
        response = await self._request(
            {"active_symbols": "full"},
            expected_msg_type="active_symbols",
            request_id=1,
        )
        return normalize_active_symbols_response(response)

    async def fetch_candles(self, symbol, timeframe, count=100):
        """Fetch and normalize historical candles; this never subscribes or trades."""
        instrument = get_instrument(symbol)
        if instrument.get("provider") != "Deriv" or instrument.get("asset_class") != "synthetic_index":
            raise ValueError("Only catalogued Deriv synthetic indices are supported.")
        if timeframe not in TIMEFRAME_GRANULARITY_SECONDS:
            raise ValueError("Unsupported Deriv candle timeframe.")
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 500:
            raise ValueError("count must be an integer between 1 and 500.")
        response = await self._request(
            {
                "ticks_history": instrument["symbol"],
                "count": count,
                "end": "latest",
                "style": "candles",
                "granularity": TIMEFRAME_GRANULARITY_SECONDS[timeframe],
            },
            expected_msg_type="candles",
            request_id=2,
        )
        candles = response.get("candles")
        if not isinstance(candles, list):
            raise ValueError("Deriv history response must contain a candle list.")
        if len(candles) > count:
            raise ValueError("Deriv returned more candles than requested.")
        normalized = [
            normalize_deriv_candle(instrument["symbol"], candle, timeframe, source="deriv")
            for candle in candles
        ]
        granularity = TIMEFRAME_GRANULARITY_SECONDS[timeframe]
        previous_epoch = None
        for observation in normalized:
            observed_at = datetime.fromisoformat(observation["timestamp"].replace("Z", "+00:00"))
            epoch = observed_at.timestamp()
            if not math.isclose(epoch % granularity, 0.0, abs_tol=1e-6):
                raise ValueError("Deriv candle timestamp is not aligned to its timeframe.")
            if previous_epoch is not None and epoch <= previous_epoch:
                raise ValueError("Deriv candles must be strictly ordered and unique.")
            previous_epoch = epoch
        self._bind_normalized_payload_digest(2, normalized)
        return normalized

    async def fetch_candle_range(self, symbol, timeframe, start_epoch, end_epoch, max_candles=500):
        """Fetch one bounded historical candle interval using explicit UTC epoch bounds."""
        instrument = get_instrument(symbol)
        if instrument.get("provider") != "Deriv" or instrument.get("asset_class") != "synthetic_index":
            raise ValueError("Only catalogued Deriv synthetic indices are supported.")
        if timeframe not in TIMEFRAME_GRANULARITY_SECONDS:
            raise ValueError("Unsupported Deriv candle timeframe.")
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 0
               for value in (start_epoch, end_epoch)):
            raise ValueError("Historical range bounds must be non-negative integer epochs.")
        if end_epoch <= start_epoch:
            raise ValueError("Historical range end must be after its start.")
        if isinstance(max_candles, bool) or not isinstance(max_candles, int) or not 2 <= max_candles <= 500:
            raise ValueError("max_candles must be an integer between 2 and 500 for an explicit range.")
        granularity = TIMEFRAME_GRANULARITY_SECONDS[timeframe]
        if start_epoch % granularity or end_epoch % granularity:
            raise ValueError("Historical range bounds must align to the candle timeframe.")
        # Both endpoints are inclusive candle timestamps: N candles span
        # exactly N - 1 intervals. Reject a range that could return N + 1.
        if end_epoch - start_epoch > granularity * (max_candles - 1):
            raise ValueError("Historical range exceeds the bounded candle batch size.")

        response = await self._request(
            {
                "ticks_history": instrument["symbol"],
                "start": start_epoch,
                "end": str(end_epoch),
                "style": "candles",
                "granularity": granularity,
            },
            expected_msg_type="candles",
            request_id=3,
        )
        candles = response.get("candles")
        if not isinstance(candles, list):
            raise ValueError("Deriv history response must contain a candle list.")
        if len(candles) > max_candles:
            raise ValueError("Deriv returned more candles than the bounded range permits.")
        normalized = [
            normalize_deriv_candle(instrument["symbol"], candle, timeframe, source="deriv")
            for candle in candles
        ]
        previous_epoch = None
        for observation in normalized:
            observed_at = datetime.fromisoformat(observation["timestamp"].replace("Z", "+00:00"))
            epoch = int(observed_at.timestamp())
            if epoch % granularity:
                raise ValueError("Deriv candle timestamp is not aligned to its timeframe.")
            if epoch < start_epoch or epoch > end_epoch:
                raise ValueError("Deriv returned a candle outside the requested historical range.")
            if previous_epoch is not None and epoch <= previous_epoch:
                raise ValueError("Deriv candles must be strictly ordered and unique.")
            previous_epoch = epoch
        self._bind_normalized_payload_digest(3, normalized)
        return normalized

    def _bind_normalized_payload_digest(self, request_id, normalized):
        """Bind a candle response to the exact batch produced by its normalizer."""
        evidence = next(
            (item for item in reversed(self.transport_evidence)
             if item.get("request_id") == request_id and item.get("response_type") == "candles"),
            None,
        )
        if evidence is None:
            raise ValueError("Normalized candles have no matching transport response evidence.")
        evidence["normalized_payload_sha256"] = normalized_candle_batch_digest(normalized)

    async def collect_candle_range(self, symbol, timeframe, start_epoch, end_epoch, max_candles=500):
        """Verify provider symbol activity before collecting a bounded historical range."""
        self.transport_evidence.clear()
        normalized_symbol = get_instrument(symbol)["symbol"]
        active = await self.discover_synthetic_symbols()
        if normalized_symbol not in {item["symbol"] for item in active}:
            raise ValueError("Deriv does not currently report this symbol as active.")
        return await self.fetch_candle_range(
            normalized_symbol, timeframe, start_epoch, end_epoch, max_candles=max_candles
        )

    async def collect_candles(self, symbol, timeframe, count=100):
        """Fetch and validate provider data without holding or opening a database connection."""
        self.transport_evidence.clear()
        normalized_symbol = get_instrument(symbol)["symbol"]
        active = await self.discover_synthetic_symbols()
        if normalized_symbol not in {item["symbol"] for item in active}:
            raise ValueError("Deriv does not currently report this symbol as active.")
        return await self.fetch_candles(normalized_symbol, timeframe, count=count)

    def persist_candles(self, connection, candles, operator_user_id=None, transport_evidence=None):
        """Atomically persist candles, sync digest, and available transport metadata."""
        if not isinstance(candles, list):
            raise ValueError("candles must be a list of normalized observations.")
        if not candles:
            raise ValueError("An empty market sync batch cannot be audited or persisted.")
        if operator_user_id is not None and (
            not isinstance(operator_user_id, str) or not operator_user_id.strip()
        ):
            raise ValueError("operator_user_id must be a non-empty user identifier.")
        # Hash the complete normalized batch in deterministic order. This is an
        # integrity fingerprint, not proof that the upstream provider is truthful.
        payload_digest = normalized_candle_batch_digest(candles)
        sync_id = "deriv_sync_" + uuid4().hex
        evidence_records = self.transport_evidence if transport_evidence is None else transport_evidence
        validate_transport_evidence_set(evidence_records)
        candle_evidence = next(
            item for item in evidence_records if item["response_type"] == "candles"
        )
        if candle_evidence["normalized_payload_sha256"] != payload_digest:
            raise ValueError(
                "Normalized candle batch does not match its collected transport evidence digest."
            )
        connection.execute("SAVEPOINT deriv_market_sync")
        try:
            results = [save_market_observation(connection, candle) for candle in candles]
            inserted_count = sum(1 for item in results if item["inserted"])
            duplicate_count = len(results) - inserted_count
            symbols = {item["symbol"] for item in results}
            timeframes = {item["timeframe"] for item in results}
            if len(symbols) > 1 or len(timeframes) > 1:
                raise ValueError("A market sync batch must contain one symbol and timeframe.")
            if results:
                symbol = next(iter(symbols))
                timeframe = next(iter(timeframes))
            else:
                raise ValueError("An empty market sync batch cannot be audited or persisted.")
            connection.execute(
                """
                INSERT INTO market_ingestion_sync_audit (
                    sync_id, provider_id, symbol, timeframe,
                    received_count, inserted_count, duplicate_count,
                    payload_sha256, operator_user_id
                ) VALUES (?, 'deriv', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sync_id, symbol, timeframe, len(results), inserted_count,
                    duplicate_count, payload_digest, operator_user_id,
                ),
            )
            for evidence in evidence_records:
                validate_transport_evidence_record(evidence)
                connection.execute(
                    """
                    INSERT INTO market_transport_evidence (
                        evidence_id, sync_id, provider_id, endpoint, request_id,
                        response_type, request_started_at, request_sent_at,
                        response_received_at, response_sha256, normalized_payload_sha256,
                        response_bytes, transport_security, provider_message_signature,
                        source_authenticity
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "deriv_evidence_" + uuid4().hex, sync_id,
                        evidence["provider_id"], evidence["endpoint"],
                        evidence["request_id"], evidence["response_type"],
                        evidence["request_started_at"], evidence["request_sent_at"],
                        evidence["response_received_at"], evidence["response_sha256"],
                        evidence["normalized_payload_sha256"],
                        evidence["response_bytes"], evidence["transport_security"],
                        evidence["provider_message_signature"], evidence["source_authenticity"],
                    ),
                )
            connection.execute("RELEASE SAVEPOINT deriv_market_sync")
        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT deriv_market_sync")
            connection.execute("RELEASE SAVEPOINT deriv_market_sync")
            raise
        return [{**item, "sync_audit_id": sync_id} for item in results]

    async def discover_and_store_candles(self, connection, symbol, timeframe, count=100):
        """Compatibility helper; production routes should collect before opening the DB."""
        normalized_symbol = get_instrument(symbol)["symbol"]
        candles = await self.collect_candles(normalized_symbol, timeframe, count=count)
        results = self.persist_candles(connection, candles, transport_evidence=self.transport_evidence)
        return {
            "provider": "Deriv",
            "symbol": normalized_symbol,
            "timeframe": timeframe,
            "received_count": len(candles),
            "inserted_count": sum(1 for item in results if item["inserted"]),
            "duplicate_count": sum(1 for item in results if not item["inserted"]),
            "read_only": True,
            "execution_triggered": False,
            "signals_generated": False,
            "observations": results,
        }
