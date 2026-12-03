"""Regression tests for authenticated market evidence envelope verification."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import unittest

from app.market_evidence_auth import canonical_payload_bytes, verify_authenticated_market_envelope


class AuthenticatedMarketEvidenceContractTests(unittest.TestCase):
    def setUp(self):
        self.secret = "test-only-provider-secret"
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        self.payload = {"symbol": "1HZ100V", "timeframe": "M1", "close": 1001.25}
        self.envelope = self.make_envelope()

    def make_envelope(self, **overrides):
        provider_id = overrides.get("provider_id", "provider-test")
        request_id = overrides.get("request_id", "request-001")
        issued_at = overrides.get("issued_at", self.now.isoformat())
        payload = overrides.get("payload", self.payload)
        message = b"\\n".join((provider_id.encode("utf-8"), request_id.encode("utf-8"), issued_at.encode("utf-8"), canonical_payload_bytes(payload)))
        signature = hmac.new(self.secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        return {"provider_id": provider_id, "request_id": request_id, "issued_at": issued_at, "payload": payload, "signature": signature}

    def verify(self, envelope=None, **kwargs):
        return verify_authenticated_market_envelope(envelope or self.envelope, provider_id="provider-test", shared_secret=self.secret, now=self.now, **kwargs)

    def test_valid_envelope_verifies_integrity_and_freshness_without_trusting_market_data(self):
        result = self.verify()
        self.assertTrue(result["signature_verified"])
        self.assertTrue(result["freshness_verified"])
        self.assertFalse(result["trust_promoted"])
        self.assertFalse(result["execution_eligible"])
        self.assertEqual(result["payload_sha256"], hashlib.sha256(canonical_payload_bytes(self.payload)).hexdigest())

    def test_payload_key_order_does_not_change_canonical_bytes(self):
        self.assertEqual(canonical_payload_bytes({"b": 2, "a": 1}), canonical_payload_bytes({"a": 1, "b": 2}))

    def test_provider_identity_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            self.verify(self.make_envelope(provider_id="attacker"))

    def test_payload_tampering_is_rejected(self):
        changed = dict(self.envelope)
        changed["payload"] = {"symbol": "XAUUSD", "timeframe": "M1", "close": 9999}
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            self.verify(changed)

    def test_signature_tampering_is_rejected(self):
        changed = dict(self.envelope)
        changed["signature"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "signature verification failed"):
            self.verify(changed)

    def test_stale_envelope_is_rejected(self):
        old = (self.now - timedelta(seconds=121)).isoformat()
        with self.assertRaisesRegex(ValueError, "is stale"):
            self.verify(self.make_envelope(issued_at=old))

    def test_future_envelope_beyond_skew_is_rejected(self):
        future = (self.now + timedelta(seconds=6)).isoformat()
        with self.assertRaisesRegex(ValueError, "future-dated"):
            self.verify(self.make_envelope(issued_at=future))

    def test_naive_timestamp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "must include a timezone"):
            self.verify(self.make_envelope(issued_at="2026-12-03T12:00:00"))

    def test_empty_secret_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "server-side"):
            verify_authenticated_market_envelope(self.envelope, provider_id="provider-test", shared_secret="", now=self.now)

    def test_non_json_or_non_finite_payload_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "finite JSON"):
            canonical_payload_bytes({"price": float("nan")})

    def test_missing_payload_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "non-empty object"):
            canonical_payload_bytes({})


if __name__ == "__main__":
    unittest.main()
