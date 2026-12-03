import hashlib
import json
import sqlite3
import unittest

from app.database import ensure_market_observation_schema
from app.deriv_public_client import DerivPublicMarketDataClient


class MarketIngestionAuditTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        ensure_market_observation_schema(self.connection)

    def tearDown(self):
        self.connection.close()

    def candles(self):
        return [
            {
                "symbol": "1HZ100V",
                "timeframe": "M1",
                "timestamp": "2026-11-21T12:00:00+00:00",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 0,
                "source": "deriv",
            },
            {
                "symbol": "1HZ100V",
                "timeframe": "M1",
                "timestamp": "2026-11-21T12:01:00+00:00",
                "open": 101,
                "high": 103,
                "low": 100,
                "close": 102,
                "volume": 0,
                "source": "deriv",
            },
        ]

    def evidence(self, candles=None):
        candles = self.candles() if candles is None else candles
        base = {
            "provider_id": "deriv",
            "endpoint": "wss://api.derivws.com/trading/v1/options/ws/public",
            "request_started_at": "2026-11-21T11:59:58+00:00",
            "request_sent_at": "2026-11-21T11:59:59+00:00",
            "response_received_at": "2026-11-21T12:00:00+00:00",
            "response_sha256": "a" * 64,
            "normalized_payload_sha256": None,
            "response_bytes": 128,
            "transport_security": "WSS_TLS",
            "provider_message_signature": "NOT_DOCUMENTED",
            "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
        }
        return [
            {**base, "request_id": 1, "response_type": "active_symbols"},
            {**base, "request_id": 2, "response_type": "candles",
             "normalized_payload_sha256": hashlib.sha256(
                 json.dumps(candles, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
             ).hexdigest(),
             "request_started_at": "2026-11-21T12:00:01+00:00",
             "request_sent_at": "2026-11-21T12:00:02+00:00",
             "response_received_at": "2026-11-21T12:00:03+00:00"},
        ]

    def test_persist_writes_atomic_digest_audit_and_returns_sync_id(self):
        candles = self.candles()
        results = DerivPublicMarketDataClient().persist_candles(
            self.connection, candles, operator_user_id=None,
            transport_evidence=self.evidence(),
        )
        self.connection.commit()

        self.assertEqual(len(results), 2)
        self.assertTrue(all(item["inserted"] for item in results))
        self.assertEqual(results[0]["sync_audit_id"], results[1]["sync_audit_id"])
        row = self.connection.execute(
            "SELECT * FROM market_ingestion_sync_audit"
        ).fetchone()
        expected = hashlib.sha256(
            json.dumps(candles, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        self.assertEqual(row["sync_id"], results[0]["sync_audit_id"])
        self.assertEqual(row["provider_id"], "deriv")
        self.assertEqual(row["symbol"], "1HZ100V")
        self.assertEqual(row["timeframe"], "M1")
        self.assertEqual(row["received_count"], 2)
        self.assertEqual(row["inserted_count"], 2)
        self.assertEqual(row["duplicate_count"], 0)
        self.assertEqual(row["payload_sha256"], expected)
        evidence_rows = self.connection.execute(
            """
            SELECT request_id, response_type, normalized_payload_sha256
            FROM market_transport_evidence WHERE sync_id = ? ORDER BY request_id
            """,
            (row["sync_id"],),
        ).fetchall()
        self.assertEqual(len(evidence_rows), 2)
        self.assertEqual(
            (evidence_rows[0]["request_id"], evidence_rows[0]["response_type"],
             evidence_rows[0]["normalized_payload_sha256"]),
            (1, "active_symbols", None),
        )
        self.assertEqual(
            (evidence_rows[1]["request_id"], evidence_rows[1]["response_type"],
             evidence_rows[1]["normalized_payload_sha256"]),
            (2, "candles", expected),
        )
        self.assertEqual(row["provenance_status"], "UNVERIFIED_TRANSPORT_SOURCE")
        self.assertIsNone(row["operator_user_id"])

    def test_changed_normalized_batch_is_rejected_before_any_database_write(self):
        candles = self.candles()
        evidence = self.evidence()
        candles[0]["close"] = 9999
        with self.assertRaisesRegex(ValueError, "does not match its collected transport evidence"):
            DerivPublicMarketDataClient().persist_candles(
                self.connection, candles, transport_evidence=evidence
            )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_observations").fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_ingestion_sync_audit").fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_transport_evidence").fetchone()[0],
            0,
        )

    def test_duplicate_batch_is_audited_without_claiming_new_inserts(self):
        client = DerivPublicMarketDataClient()
        candles = self.candles()
        client.persist_candles(self.connection, candles, transport_evidence=self.evidence())
        second = client.persist_candles(self.connection, candles, transport_evidence=self.evidence())
        self.connection.commit()

        self.assertTrue(all(not item["inserted"] for item in second))
        self.assertEqual(len({item["sync_audit_id"] for item in second}), 1)
        second_sync_id = second[0]["sync_audit_id"]
        row = self.connection.execute(
            "SELECT received_count, inserted_count, duplicate_count FROM market_ingestion_sync_audit WHERE sync_id = ?",
            (second_sync_id,),
        ).fetchone()
        self.assertEqual(tuple(row), (2, 0, 2))

    def test_mixed_symbol_or_timeframe_batch_rolls_back_observations_and_audit(self):
        candles = self.candles()
        candles[1]["symbol"] = "1HZ10V"
        with self.assertRaisesRegex(ValueError, "one symbol and timeframe"):
            DerivPublicMarketDataClient().persist_candles(self.connection, candles, transport_evidence=self.evidence(candles))
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_observations").fetchone()[0],
            0,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_ingestion_sync_audit").fetchone()[0],
            0,
        )

    def test_empty_batch_and_invalid_operator_are_rejected(self):
        client = DerivPublicMarketDataClient()
        with self.assertRaisesRegex(ValueError, "empty market sync"):
            client.persist_candles(self.connection, [])
        with self.assertRaisesRegex(ValueError, "operator_user_id"):
            client.persist_candles(self.connection, self.candles(), operator_user_id="  ")
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM market_ingestion_sync_audit").fetchone()[0],
            0,
        )

    def test_audit_ledger_is_append_only_at_database_level(self):
        result = DerivPublicMarketDataClient().persist_candles(
            self.connection, self.candles(), transport_evidence=self.evidence()
        )
        sync_id = result[0]["sync_audit_id"]
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "UPDATE market_ingestion_sync_audit SET inserted_count = 0 WHERE sync_id = ?",
                (sync_id,),
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "DELETE FROM market_ingestion_sync_audit WHERE sync_id = ?",
                (sync_id,),
            )


if __name__ == "__main__":
    unittest.main()
