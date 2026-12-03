"""Fail-closed verification primitives for authenticated market evidence envelopes.

This module does not connect to a provider or promote observations to trusted
market data. It verifies a provider-signed/shared-secret envelope only; callers
must separately validate instrument contracts, candle semantics, transport
identity, freshness policy, and persistence provenance.
"""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re

_SIGNATURE_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def canonical_payload_bytes(payload):
    """Serialize a JSON-compatible payload deterministically for signing."""
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Authenticated evidence payload must be a non-empty object.")
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError("Authenticated evidence payload must be finite JSON data.") from error
    return encoded.encode("utf-8")


def verify_authenticated_market_envelope(envelope, *, provider_id, shared_secret, now=None, max_age_seconds=120, allowed_future_skew_seconds=5):
    """Verify provider identity, HMAC integrity, and bounded envelope age.

    shared_secret must come from server-side secret storage. Never accept it
    from a request body or return it in verification results. This helper is
    deliberately not wired into ingestion until a provider-specific adapter
    and independent provider-key provisioning process are implemented.
    """
    if not isinstance(envelope, dict):
        raise ValueError("Authenticated market envelope must be an object.")
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("Expected provider identity is required.")
    if not isinstance(shared_secret, (str, bytes)) or not shared_secret:
        raise ValueError("A server-side provider verification secret is required.")
    if not isinstance(max_age_seconds, int) or max_age_seconds < 1:
        raise ValueError("max_age_seconds must be a positive integer.")
    if not isinstance(allowed_future_skew_seconds, int) or allowed_future_skew_seconds < 0:
        raise ValueError("allowed_future_skew_seconds must be a non-negative integer.")

    supplied_provider = envelope.get("provider_id")
    request_id = envelope.get("request_id")
    issued_at = envelope.get("issued_at")
    signature = envelope.get("signature")
    payload = envelope.get("payload")
    if supplied_provider != provider_id.strip():
        raise ValueError("Authenticated market envelope provider identity mismatch.")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
        raise ValueError("Authenticated market envelope request_id is invalid.")
    if not isinstance(issued_at, str) or not issued_at.strip():
        raise ValueError("Authenticated market envelope issued_at is required.")
    if not isinstance(signature, str) or not _SIGNATURE_RE.fullmatch(signature):
        raise ValueError("Authenticated market envelope signature is malformed.")

    try:
        parsed_time = datetime.fromisoformat(issued_at.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("Authenticated market envelope issued_at is invalid.") from error
    if parsed_time.tzinfo is None or parsed_time.utcoffset() is None:
        raise ValueError("Authenticated market envelope issued_at must include a timezone.")
    issued_utc = parsed_time.astimezone(timezone.utc)
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        raise ValueError("Verification reference time must include a timezone.")
    reference = reference.astimezone(timezone.utc)
    age_seconds = (reference - issued_utc).total_seconds()
    if age_seconds > max_age_seconds:
        raise ValueError("Authenticated market envelope is stale.")
    if age_seconds < -allowed_future_skew_seconds:
        raise ValueError("Authenticated market envelope is future-dated.")

    payload_bytes = canonical_payload_bytes(payload)
    secret_bytes = shared_secret.encode("utf-8") if isinstance(shared_secret, str) else shared_secret
    signed_message = b"\\n".join((provider_id.strip().encode("utf-8"), request_id.encode("utf-8"), issued_at.encode("utf-8"), payload_bytes))
    expected_signature = hmac.new(secret_bytes, signed_message, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_signature, signature.lower()):
        raise ValueError("Authenticated market envelope signature verification failed.")

    return {
        "provider_id": provider_id.strip(),
        "request_id": request_id,
        "issued_at": issued_utc.isoformat(),
        "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "signature_verified": True,
        "freshness_verified": True,
        "trust_promoted": False,
        "execution_eligible": False,
    }
