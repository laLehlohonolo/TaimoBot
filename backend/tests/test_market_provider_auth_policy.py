import unittest

from app.market_provider_auth_policy import (
    DERIV_PUBLIC_ENDPOINT,
    assess_market_data_authentication,
)


class MarketProviderAuthenticationPolicyTests(unittest.TestCase):
    def test_deriv_public_feed_is_not_misrepresented_as_message_authenticated(self):
        result = assess_market_data_authentication("deriv")
        self.assertEqual(result["endpoint"], DERIV_PUBLIC_ENDPOINT)
        self.assertEqual(result["authentication_model"], "PUBLIC_NO_AUTH")
        self.assertEqual(result["transport_security"], "WSS_TLS")
        self.assertEqual(result["provider_message_signature"], "NOT_DOCUMENTED")
        self.assertEqual(
            result["source_authenticity"], "NOT_CRYPTOGRAPHICALLY_VERIFIED"
        )
        self.assertFalse(result["provider_signature_verification_supported"])
        self.assertFalse(result["trust_eligible"])
        self.assertFalse(result["execution_eligible"])

    def test_deriv_provider_id_matching_is_case_and_whitespace_insensitive(self):
        result = assess_market_data_authentication("  DeRiV  ")
        self.assertEqual(result["authentication_model"], "PUBLIC_NO_AUTH")
        self.assertFalse(result["trust_eligible"])

    def test_unknown_provider_fails_closed_without_inventing_capabilities(self):
        result = assess_market_data_authentication("some-feed")
        self.assertEqual(result["authentication_model"], "UNASSESSED")
        self.assertEqual(result["transport_security"], "UNASSESSED")
        self.assertEqual(result["provider_message_signature"], "UNASSESSED")
        self.assertEqual(result["source_authenticity"], "UNVERIFIED")
        self.assertFalse(result["trust_eligible"])
        self.assertFalse(result["execution_eligible"])

    def test_missing_provider_fails_closed(self):
        result = assess_market_data_authentication(None)
        self.assertEqual(result["authentication_model"], "UNASSESSED")
        self.assertFalse(result["trust_eligible"])


if __name__ == "__main__":
    unittest.main()
