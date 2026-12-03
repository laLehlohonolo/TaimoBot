import json
import sqlite3
import unittest
from unittest.mock import patch

from app.database import ensure_market_observation_schema
from app.deriv_public_client import (
    DERIV_PUBLIC_WS_URL,
    DerivPublicMarketDataClient,
    validate_transport_evidence_record,
    validate_transport_evidence_set,
    normalized_candle_batch_digest,
)
from app.deriv_market_data import normalize_deriv_candle, normalize_active_symbols_response
from app.market_observation_store import list_market_observations


class FakeSocket:
    def __init__(self, response):
        self.responses = list(response) if isinstance(response, list) else [response]
        self.sent = []

    async def send(self, payload):
        self.sent.append(json.loads(payload))

    async def recv(self):
        if len(self.responses) > 1:
            response = self.responses.pop(0)
        else:
            response = self.responses[0]
        return json.dumps(response)


class FakeSocketContext:
    def __init__(self, socket):
        self.socket = socket

    async def __aenter__(self):
        return self.socket

    async def __aexit__(self, exc_type, exc, tb):
        return False


class DerivPublicClientTests(unittest.IsolatedAsyncioTestCase):
    def active_record(self, symbol="1HZ100V"):
        return {
            "underlying_symbol": symbol,
            "underlying_symbol_name": "Volatility 100 (1s) Index",
            "market": "synthetic_index",
            "subgroup": "synthetics",
            "submarket": "random_index",
            "pip_size": 2,
            "exchange_is_open": 1,
            "is_trading_suspended": 0,
            "trade_count": 0,
            "underlying_symbol_type": "stockindex",
        }

    def history_response(self):
        return {
            "msg_type": "candles",
            "req_id": 2,
            "candles": [
                {"epoch": 1795256100, "open": 1000, "high": 1002, "low": 999, "close": 1001},
                {"epoch": 1795256160, "open": 1001, "high": 1003, "low": 1000, "close": 1002},
            ],
        }

    async def test_discovery_uses_public_endpoint_and_only_returns_known_synthetics(self):
        socket = FakeSocket({
            "msg_type": "active_symbols",
            "req_id": 1,
            "active_symbols": [self.active_record(), self.active_record("EURUSD")],
        })
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)) as connect:
            result = await DerivPublicMarketDataClient().discover_synthetic_symbols()
        self.assertEqual([item["symbol"] for item in result], ["1HZ100V"])
        self.assertEqual(connect.call_args.args[0], DERIV_PUBLIC_WS_URL)
        self.assertEqual(socket.sent, [{"active_symbols": "full", "req_id": 1}])
        self.assertTrue(all(item["execution_eligible"] is False for item in result))

    async def test_fetch_candles_uses_history_only_and_normalizes_data(self):
        socket = FakeSocket(self.history_response())
        client = DerivPublicMarketDataClient()
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            candles = await client.fetch_candles("1HZ100V", "M1", count=2)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0]["source"], "deriv")
        self.assertFalse(candles[0]["execution_eligible"])
        self.assertEqual(
            client.transport_evidence[-1]["normalized_payload_sha256"],
            normalized_candle_batch_digest(candles),
        )
        self.assertEqual(socket.sent, [{
            "ticks_history": "1HZ100V", "count": 2, "end": "latest",
            "style": "candles", "granularity": 60, "req_id": 2,
        }])

    async def test_fetch_candle_range_uses_explicit_bounded_start_and_end(self):
        response = self.history_response()
        response["req_id"] = 3
        socket = FakeSocket(response)
        client = DerivPublicMarketDataClient()
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            candles = await client.fetch_candle_range(
                "1HZ100V", "M1", 1795256100, 1795256160, max_candles=2
            )
        self.assertEqual(len(candles), 2)
        self.assertEqual(
            client.transport_evidence[-1]["normalized_payload_sha256"],
            normalized_candle_batch_digest(candles),
        )
        self.assertEqual(socket.sent, [{
            "ticks_history": "1HZ100V", "start": 1795256100,
            "end": "1795256160", "style": "candles",
            "granularity": 60, "req_id": 3,
        }])

    async def test_fetch_candle_range_rejects_oversized_and_unaligned_windows(self):
        client = DerivPublicMarketDataClient()
        # 500 inclusive candle timestamps span 499 intervals; 500 intervals
        # could return 501 candles and must be rejected before network access.
        with self.assertRaisesRegex(ValueError, "exceeds the bounded"):
            await client.fetch_candle_range(
                "1HZ100V", "M1", 0, 60 * 500, max_candles=500
            )
        with self.assertRaisesRegex(ValueError, "between 2 and 500"):
            await client.fetch_candle_range(
                "1HZ100V", "M1", 0, 60, max_candles=1
            )
        with self.assertRaisesRegex(ValueError, "exceeds the bounded"):
            await client.fetch_candle_range(
                "1HZ100V", "M1", 0, 60 * 501, max_candles=500
            )
        with self.assertRaisesRegex(ValueError, "align"):
            await client.fetch_candle_range(
                "1HZ100V", "M1", 1, 61, max_candles=2
            )

    async def test_fetch_candle_range_rejects_provider_candles_outside_requested_window(self):
        response = self.history_response()
        response["req_id"] = 3
        socket = FakeSocket(response)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "outside the requested"):
                await DerivPublicMarketDataClient().fetch_candle_range(
                    "1HZ100V", "M1", 1795256160, 1795256220, max_candles=2
                )

    async def test_rejects_provider_candle_batch_larger_than_requested(self):
        response = self.history_response()
        response["candles"] = response["candles"] * 2
        socket = FakeSocket(response)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "more candles than requested"):
                await DerivPublicMarketDataClient().fetch_candles("1HZ100V", "M1", count=2)

    async def test_rejects_deriv_candles_out_of_order_or_with_duplicate_timestamps(self):
        response = self.history_response()
        response["candles"] = list(reversed(response["candles"]))
        socket = FakeSocket(response)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "strictly ordered and unique"):
                await DerivPublicMarketDataClient().fetch_candles("1HZ100V", "M1", count=2)

        response = self.history_response()
        response["candles"][1]["epoch"] = response["candles"][0]["epoch"]
        socket = FakeSocket(response)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "strictly ordered and unique"):
                await DerivPublicMarketDataClient().fetch_candles("1HZ100V", "M1", count=2)

    async def test_rejects_deriv_candle_timestamp_not_aligned_to_timeframe(self):
        response = self.history_response()
        response["candles"][0]["epoch"] += 1
        socket = FakeSocket(response)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "not aligned to its timeframe"):
                await DerivPublicMarketDataClient().fetch_candles("1HZ100V", "M1", count=2)

    async def test_deriv_candle_normalizer_rejects_epoch_outside_datetime_range(self):
        candle = {"epoch": 1e300, "open": 1000, "high": 1002, "low": 999, "close": 1001}
        with self.assertRaisesRegex(ValueError, "outside the supported timestamp range"):
            normalize_deriv_candle("1HZ100V", candle, "M1")

    async def test_deriv_candle_normalizer_rejects_non_deriv_instruments(self):
        candle = {"epoch": 1795256100, "open": 1000, "high": 1002, "low": 999, "close": 1001}
        with self.assertRaisesRegex(ValueError, "Deriv synthetic"):
            normalize_deriv_candle("XAUUSD", candle, "M1")

    async def test_active_symbol_discovery_rejects_duplicate_synthetic_records(self):
        record = self.active_record()
        duplicate = {**record, "underlying_symbol_name": "Conflicting duplicate name"}
        socket = FakeSocket({
            "msg_type": "active_symbols",
            "req_id": 1,
            "active_symbols": [record, duplicate],
        })
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "duplicate synthetic symbol"):
                await DerivPublicMarketDataClient().discover_synthetic_symbols()

    async def test_active_symbol_metadata_must_match_catalogued_asset_class(self):
        record = self.active_record()
        record["market"] = "forex"
        socket = FakeSocket({
            "msg_type": "active_symbols",
            "req_id": 1,
            "active_symbols": [record],
        })
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "market metadata does not match"):
                await DerivPublicMarketDataClient().discover_synthetic_symbols()

    async def test_active_symbol_contract_rejects_invalid_required_metadata(self):
        invalid_cases = [
            ("pip_size", 0, "pip_size must be a finite positive number"),
            ("pip_size", float("inf"), "pip_size must be a finite positive number"),
            ("pip_size", True, "pip_size must be a finite positive number"),
            ("market", "", "metadata is incomplete"),
            ("subgroup", "   ", "metadata is incomplete"),
            ("submarket", None, "metadata is incomplete"),
            ("underlying_symbol_name", "", "metadata is incomplete"),
            ("trade_count", -1, "trade_count must be a non-negative integer"),
            ("trade_count", True, "trade_count must be a non-negative integer"),
            ("trade_count", 1.5, "trade_count must be a non-negative integer"),
            ("exchange_is_open", True, "exchange_is_open must be 0 or 1"),
            ("is_trading_suspended", 2, "is_trading_suspended must be 0 or 1"),
        ]
        for field, value, message in invalid_cases:
            with self.subTest(field=field, value=value):
                record = self.active_record()
                record[field] = value
                with self.assertRaisesRegex(ValueError, message):
                    normalize_active_symbols_response({
                        "msg_type": "active_symbols",
                        "active_symbols": [record],
                    })

    async def test_active_symbol_contract_preserves_missing_optional_type_without_fabrication(self):
        record = self.active_record()
        record.pop("underlying_symbol_type")
        result = normalize_active_symbols_response({
            "msg_type": "active_symbols",
            "active_symbols": [record],
        })
        self.assertEqual(len(result), 1)
        self.assertIsNone(result[0]["underlying_symbol_type"])
        self.assertEqual(
            result[0]["missing_provider_metadata"],
            ["underlying_symbol_type"],
        )
        self.assertEqual(
            result[0]["provider_metadata_status"],
            "INCOMPLETE_PROVIDER_RESPONSE",
        )
        self.assertFalse(result[0]["execution_eligible"])

    async def test_rejects_non_deriv_symbols_invalid_timeframes_and_counts_before_network(self):
        client = DerivPublicMarketDataClient()
        for args in (("EURUSD", "M1", 10), ("1HZ100V", "M2", 10),
                     ("1HZ100V", "M1", 0), ("1HZ100V", "M1", 501),
                     ("1HZ100V", "M1", True)):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    await client.fetch_candles(*args)

    async def test_provider_error_and_unexpected_response_are_rejected(self):
        client = DerivPublicMarketDataClient()
        error_socket = FakeSocket({
            "req_id": 2, "msg_type": "candles",
            "error": {"message": "Unknown symbol"},
        })
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(error_socket)):
            with self.assertRaisesRegex(RuntimeError, "Unknown symbol"):
                await client.fetch_candles("1HZ100V", "M1", 1)
        bad_socket = FakeSocket({"req_id": 2, "msg_type": "tick"})
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(bad_socket)):
            with self.assertRaisesRegex(ValueError, "unexpected response"):
                await client.fetch_candles("1HZ100V", "M1", 1)

    async def test_collect_candles_finishes_without_database_connection(self):
        contexts = [
            FakeSocketContext(FakeSocket({
                "msg_type": "active_symbols", "req_id": 1,
                "active_symbols": [self.active_record()],
            })),
            FakeSocketContext(FakeSocket(self.history_response())),
        ]
        with patch("app.deriv_public_client.websockets.connect", side_effect=contexts):
            candles = await DerivPublicMarketDataClient().collect_candles("1HZ100V", "M1", 2)
        self.assertEqual(len(candles), 2)
        self.assertTrue(all(candle["execution_eligible"] is False for candle in candles))

    async def test_persist_candles_is_separate_and_atomic(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(connection)
        contexts = [
            FakeSocketContext(FakeSocket({
                "msg_type": "active_symbols", "req_id": 1,
                "active_symbols": [self.active_record()],
            })),
            FakeSocketContext(FakeSocket(self.history_response())),
        ]
        client = DerivPublicMarketDataClient()
        with patch("app.deriv_public_client.websockets.connect", side_effect=contexts):
            candles = await client.collect_candles("1HZ100V", "M1", 2)
        results = client.persist_candles(
            connection, candles, transport_evidence=client.transport_evidence
        )
        self.assertEqual(sum(1 for item in results if item["inserted"]), 2)
        self.assertEqual(len(list_market_observations(connection, symbol="1HZ100V", timeframe="M1")), 2)
        evidence = connection.execute(
            "SELECT * FROM market_transport_evidence ORDER BY response_type"
        ).fetchall()
        self.assertEqual(len(evidence), 2)
        self.assertEqual(
            {item["response_type"] for item in evidence},
            {"active_symbols", "candles"},
        )
        for item in evidence:
            self.assertEqual(item["provider_id"], "deriv")
            self.assertEqual(item["transport_security"], "WSS_TLS")
            self.assertEqual(item["provider_message_signature"], "NOT_DOCUMENTED")
            self.assertEqual(
                item["source_authenticity"], "NOT_CRYPTOGRAPHICALLY_VERIFIED"
            )
            self.assertEqual(len(item["response_sha256"]), 64)
            self.assertGreater(item["response_bytes"], 0)
            self.assertLessEqual(item["request_started_at"], item["request_sent_at"])
            self.assertLessEqual(item["request_sent_at"], item["response_received_at"])
        evidence_id = evidence[0]["evidence_id"]
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE market_transport_evidence SET response_bytes = response_bytes + 1 WHERE evidence_id = ?",
                (evidence_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "DELETE FROM market_transport_evidence WHERE evidence_id = ?",
                (evidence_id,),
            )
        connection.close()

    async def test_discover_and_store_is_idempotent_and_never_execution_eligible(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(connection)
        active_socket = FakeSocket({
            "msg_type": "active_symbols", "req_id": 1,
            "active_symbols": [self.active_record()],
        })
        history_socket = FakeSocket(self.history_response())
        contexts = [FakeSocketContext(active_socket), FakeSocketContext(history_socket)]
        with patch("app.deriv_public_client.websockets.connect", side_effect=contexts):
            client = DerivPublicMarketDataClient()
            first = await client.discover_and_store_candles(connection, "1HZ100V", "M1", 2)
        self.assertEqual(first["received_count"], 2)
        self.assertEqual(first["inserted_count"], 2)
        self.assertTrue(first["read_only"])
        self.assertFalse(first["execution_triggered"])
        self.assertFalse(first["signals_generated"])
        rows = list_market_observations(connection, symbol="1HZ100V", timeframe="M1")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["execution_eligible"] is False for row in rows))
        connection.close()

    async def test_repeat_sync_counts_existing_candles_as_duplicates(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(connection)
        contexts = []
        for _ in range(2):
            contexts.extend([
                FakeSocketContext(FakeSocket({
                    "msg_type": "active_symbols", "req_id": 1,
                    "active_symbols": [self.active_record()],
                })),
                FakeSocketContext(FakeSocket(self.history_response())),
            ])
        with patch("app.deriv_public_client.websockets.connect", side_effect=contexts):
            client = DerivPublicMarketDataClient()
            await client.discover_and_store_candles(connection, "1HZ100V", "M1", 2)
            second = await client.discover_and_store_candles(connection, "1HZ100V", "M1", 2)
        self.assertEqual(second["inserted_count"], 0)
        self.assertEqual(second["duplicate_count"], 2)
        self.assertEqual(len(list_market_observations(connection)), 2)
        evidence_rows = connection.execute(
            "SELECT sync_id, COUNT(*) AS evidence_count FROM market_transport_evidence GROUP BY sync_id ORDER BY sync_id"
        ).fetchall()
        self.assertEqual(len(evidence_rows), 2)
        self.assertEqual([row["evidence_count"] for row in evidence_rows], [2, 2])
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM market_transport_evidence").fetchone()[0],
            4,
        )
        connection.close()

    async def test_database_failure_rolls_back_entire_candle_batch(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(connection)
        connection.execute("""
            CREATE TRIGGER reject_second_deriv_candle
            BEFORE INSERT ON market_observations
            WHEN NEW.observed_at = '2026-11-21T10:16:00+00:00'
            BEGIN SELECT RAISE(ABORT, 'test batch failure'); END;
        """)
        contexts = [
            FakeSocketContext(FakeSocket({
                "msg_type": "active_symbols", "req_id": 1,
                "active_symbols": [self.active_record()],
            })),
            FakeSocketContext(FakeSocket(self.history_response())),
        ]
        with patch("app.deriv_public_client.websockets.connect", side_effect=contexts):
            client = DerivPublicMarketDataClient()
            with self.assertRaises(sqlite3.IntegrityError):
                await client.discover_and_store_candles(
                    connection, "1HZ100V", "M1", 2
                )
        self.assertEqual(list_market_observations(connection), [])
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM market_ingestion_sync_audit").fetchone()[0],
            0,
        )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM market_transport_evidence").fetchone()[0],
            0,
        )
        connection.close()

    async def test_rejects_catalogued_symbol_not_active_on_deriv(self):
        socket = FakeSocket({
            "msg_type": "active_symbols", "req_id": 1,
            "active_symbols": [self.active_record("R_50")],
        })
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(connection)
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaisesRegex(ValueError, "does not currently report this symbol as active"):
                await DerivPublicMarketDataClient().discover_and_store_candles(
                    connection, "1HZ100V", "M1", 1
                )
        connection.close()


    async def test_unmatched_response_is_ignored_before_matching_response(self):
        matching = self.history_response()
        socket = FakeSocket([
            {"msg_type": "candles", "req_id": 999, "candles": []},
            matching,
        ])
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            candles = await DerivPublicMarketDataClient().fetch_candles(
                "1HZ100V", "M1", count=2
            )
        self.assertEqual(len(candles), 2)
        self.assertEqual(socket.sent[0]["req_id"], 2)

    async def test_unmatched_request_ids_do_not_extend_request_deadline(self):
        socket = FakeSocket({"msg_type": "candles", "req_id": 999, "candles": []})
        with patch("app.deriv_public_client.websockets.connect", return_value=FakeSocketContext(socket)):
            with self.assertRaises(TimeoutError):
                await DerivPublicMarketDataClient(timeout=0.01).fetch_candles(
                    "1HZ100V", "M1", count=1
                )


    def test_transport_evidence_validator_accepts_well_formed_unverified_record(self):
        evidence = {
            "provider_id": "deriv",
            "endpoint": DERIV_PUBLIC_WS_URL,
            "request_id": 2,
            "response_type": "candles",
            "request_started_at": "2026-12-03T05:00:00+00:00",
            "request_sent_at": "2026-12-03T05:00:01+00:00",
            "response_received_at": "2026-12-03T05:00:02+00:00",
            "response_sha256": "a" * 64,
            "normalized_payload_sha256": "b" * 64,
            "response_bytes": 128,
            "transport_security": "WSS_TLS",
            "provider_message_signature": "NOT_DOCUMENTED",
            "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
        }
        self.assertEqual(validate_transport_evidence_record(evidence), evidence)

    def test_transport_evidence_validator_rejects_tampered_or_incomplete_records(self):
        valid = {
            "provider_id": "deriv",
            "endpoint": DERIV_PUBLIC_WS_URL,
            "request_id": 2,
            "response_type": "candles",
            "request_started_at": "2026-12-03T05:00:00+00:00",
            "request_sent_at": "2026-12-03T05:00:01+00:00",
            "response_received_at": "2026-12-03T05:00:02+00:00",
            "response_sha256": "a" * 64,
            "normalized_payload_sha256": "b" * 64,
            "response_bytes": 128,
            "transport_security": "WSS_TLS",
            "provider_message_signature": "NOT_DOCUMENTED",
            "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
        }
        mutations = [
            ("provider_id", "other-provider"),
            ("endpoint", "wss://example.invalid"),
            ("request_id", True),
            ("response_type", "buy"),
            ("request_started_at", "2026-12-03T05:00:00"),
            ("request_sent_at", "not-a-timestamp"),
            ("response_received_at", "2026-12-03T04:59:59+00:00"),
            ("response_sha256", "not-a-digest"),
            ("normalized_payload_sha256", "not-a-digest"),
            ("response_bytes", 0),
            ("response_bytes", True),
            ("transport_security", "PLAINTEXT"),
            ("provider_message_signature", "VERIFIED"),
            ("source_authenticity", "VERIFIED"),
        ]
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                evidence = dict(valid)
                evidence[field] = value
                with self.assertRaises(ValueError):
                    validate_transport_evidence_record(evidence)
        incomplete = dict(valid)
        incomplete.pop("response_sha256")
        with self.assertRaisesRegex(ValueError, "exactly the required fields"):
            validate_transport_evidence_record(incomplete)


    def test_transport_evidence_validator_enforces_request_response_correlation(self):
        valid = {
            "provider_id": "deriv",
            "endpoint": DERIV_PUBLIC_WS_URL,
            "request_id": 1,
            "response_type": "active_symbols",
            "request_started_at": "2026-12-03T05:00:00+00:00",
            "request_sent_at": "2026-12-03T05:00:01+00:00",
            "response_received_at": "2026-12-03T05:00:02+00:00",
            "response_sha256": "a" * 64,
            "normalized_payload_sha256": None,
            "response_bytes": 128,
            "transport_security": "WSS_TLS",
            "provider_message_signature": "NOT_DOCUMENTED",
            "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
        }
        self.assertEqual(validate_transport_evidence_record(valid), valid)

        for request_id, response_type in (
            (1, "candles"),
            (2, "active_symbols"),
            (3, "active_symbols"),
        ):
            with self.subTest(request_id=request_id, response_type=response_type):
                evidence = dict(valid, request_id=request_id, response_type=response_type)
                with self.assertRaisesRegex(ValueError, "does not match"):
                    validate_transport_evidence_record(evidence)

        for request_id in (2, 3):
            evidence = dict(valid, request_id=request_id, response_type="candles", normalized_payload_sha256="b" * 64)
            self.assertEqual(validate_transport_evidence_record(evidence), evidence)


    def test_transport_evidence_set_requires_discovery_and_one_candle_response(self):
        def record(request_id, response_type, started, sent, received):
            return {
                "provider_id": "deriv",
                "endpoint": DERIV_PUBLIC_WS_URL,
                "request_id": request_id,
                "response_type": response_type,
                "request_started_at": started,
                "request_sent_at": sent,
                "response_received_at": received,
                "response_sha256": "a" * 64,
                "normalized_payload_sha256": "b" * 64 if response_type == "candles" else None,
                "response_bytes": 128,
                "transport_security": "WSS_TLS",
                "provider_message_signature": "NOT_DOCUMENTED",
                "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
            }

        active = record(1, "active_symbols", "2026-12-03T05:00:00+00:00",
                        "2026-12-03T05:00:01+00:00", "2026-12-03T05:00:02+00:00")
        candles = record(2, "candles", "2026-12-03T05:00:03+00:00",
                         "2026-12-03T05:00:04+00:00", "2026-12-03T05:00:05+00:00")
        self.assertEqual(validate_transport_evidence_set([active, candles]), [active, candles])

        range_candles = dict(candles, request_id=3)
        self.assertEqual(validate_transport_evidence_set([active, range_candles]), [active, range_candles])

        invalid_sets = (
            [],
            [active],
            [candles],
            [active, dict(candles, request_id=1, response_type="active_symbols")],
            [active, candles, dict(candles, request_id=3)],
            [dict(active, response_received_at="2026-12-03T05:00:04+00:00"),
             dict(candles, request_started_at="2026-12-03T05:00:03+00:00")],
        )
        for evidence_set in invalid_sets:
            with self.subTest(evidence_set=evidence_set):
                with self.assertRaises(ValueError):
                    validate_transport_evidence_set(evidence_set)


if __name__ == "__main__":
    unittest.main()
