"""Provider-specific market-data authentication capability assessment.

This is a conservative documentation-backed policy, not a feed adapter.
Deriv's public market-data WebSocket is documented as requiring no
authentication. Do not confuse WSS transport encryption with a provider-signed
message or authenticated market-data provenance.
"""

DERIV_PUBLIC_ENDPOINT = "wss://api.derivws.com/trading/v1/options/ws/public"


def assess_market_data_authentication(provider_id):
    """Return a fail-closed authentication assessment for a configured provider."""
    normalized = provider_id.strip().lower() if isinstance(provider_id, str) else ""
    if normalized in {"deriv", "deriv-public", "deriv_public", "deriv_public_ws"}:
        return {
            "provider_id": provider_id,
            "endpoint": DERIV_PUBLIC_ENDPOINT,
            "authentication_model": "PUBLIC_NO_AUTH",
            "transport_security": "WSS_TLS",
            "provider_message_signature": "NOT_DOCUMENTED",
            "source_authenticity": "NOT_CRYPTOGRAPHICALLY_VERIFIED",
            "provider_signature_verification_supported": False,
            "trust_eligible": False,
            "execution_eligible": False,
            "reason": (
                "Deriv documents this public endpoint as unauthenticated. "
                "WSS protects the transport but does not establish a provider "
                "signature over each market-data message."
            ),
        }

    return {
        "provider_id": provider_id,
        "endpoint": None,
        "authentication_model": "UNASSESSED",
        "transport_security": "UNASSESSED",
        "provider_message_signature": "UNASSESSED",
        "source_authenticity": "UNVERIFIED",
        "provider_signature_verification_supported": False,
        "trust_eligible": False,
        "execution_eligible": False,
        "reason": "No provider-specific authentication contract has been independently assessed.",
    }
