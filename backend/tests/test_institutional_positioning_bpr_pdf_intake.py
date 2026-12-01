import hashlib
import unittest
from datetime import date, datetime, timezone

from app.institutional_positioning.bpr_pdf_intake import (
    BPRPDFArtifactSubmission,
    BPRPDFIntakeReason,
    BPRPDFIntakeStatus,
    assess_bpr_pdf_artifact,
)


PDF = b"%PDF-1.7\n% quarantined test fixture\n"
PUBLISHED = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
RETRIEVED = datetime(2026, 11, 1, 9, 5, tzinfo=timezone.utc)


def submission(**overrides):
    values = {
        "source_id": "CFTC",
        "dataset_id": "CFTC_BPR_MONTHLY_PDF",
        "report_date": date(2026, 10, 1),
        "published_at": PUBLISHED,
        "retrieved_at": RETRIEVED,
        "source_uri": "https://www.cftc.gov/MarketReports/BankParticipationReports/index.htm",
        "license_notes": "Official CFTC public report; retain source attribution.",
        "filename": "bpr-october-2026.pdf",
        "payload": PDF,
        "declared_sha256": hashlib.sha256(PDF).hexdigest(),
    }
    values.update(overrides)
    return BPRPDFArtifactSubmission(**values)


class BPRPDFIntakeTests(unittest.TestCase):
    def test_valid_pdf_envelope_is_accepted_for_quarantine_only(self):
        result = assess_bpr_pdf_artifact(submission())
        self.assertTrue(result.accepted)
        self.assertEqual(result.status, BPRPDFIntakeStatus.ACCEPTED_FOR_QUARANTINE)
        self.assertEqual(result.reasons, ())

    def test_original_payload_digest_is_computed(self):
        result = assess_bpr_pdf_artifact(submission())
        self.assertEqual(result.computed_sha256, hashlib.sha256(PDF).hexdigest())

    def test_original_byte_count_is_reported(self):
        self.assertEqual(assess_bpr_pdf_artifact(submission()).byte_count, len(PDF))

    def test_payload_bytes_are_not_mutated(self):
        original = submission()
        before = original.payload
        assess_bpr_pdf_artifact(original)
        self.assertEqual(original.payload, before)

    def test_empty_payload_is_quarantined(self):
        result = assess_bpr_pdf_artifact(submission(payload=b"", declared_sha256=hashlib.sha256(b"").hexdigest()))
        self.assertIn(BPRPDFIntakeReason.EMPTY_PAYLOAD, result.reasons)

    def test_non_bytes_payload_is_quarantined(self):
        result = assess_bpr_pdf_artifact(submission(payload="not bytes"))
        self.assertIn(BPRPDFIntakeReason.PAYLOAD_NOT_BYTES, result.reasons)

    def test_missing_pdf_signature_is_quarantined(self):
        payload = b"not a PDF"
        result = assess_bpr_pdf_artifact(submission(payload=payload, declared_sha256=hashlib.sha256(payload).hexdigest()))
        self.assertIn(BPRPDFIntakeReason.PDF_SIGNATURE_MISSING, result.reasons)

    def test_hash_mismatch_is_quarantined(self):
        result = assess_bpr_pdf_artifact(submission(declared_sha256="0" * 64))
        self.assertIn(BPRPDFIntakeReason.HASH_MISMATCH, result.reasons)

    def test_malformed_hash_is_quarantined(self):
        result = assess_bpr_pdf_artifact(submission(declared_sha256="bad"))
        self.assertIn(BPRPDFIntakeReason.HASH_MISSING_OR_MALFORMED, result.reasons)

    def test_uppercase_hash_is_accepted(self):
        digest = hashlib.sha256(PDF).hexdigest().upper()
        self.assertTrue(assess_bpr_pdf_artifact(submission(declared_sha256=digest)).accepted)

    def test_publication_timestamp_must_be_timezone_aware(self):
        result = assess_bpr_pdf_artifact(submission(published_at=datetime(2026, 11, 1, 9, 0)))
        self.assertIn(BPRPDFIntakeReason.INVALID_PUBLISHED_AT, result.reasons)

    def test_retrieval_timestamp_must_be_timezone_aware(self):
        result = assess_bpr_pdf_artifact(submission(retrieved_at=datetime(2026, 11, 1, 9, 5)))
        self.assertIn(BPRPDFIntakeReason.INVALID_RETRIEVED_AT, result.reasons)

    def test_retrieval_cannot_precede_publication(self):
        earlier = datetime(2026, 11, 1, 8, 59, tzinfo=timezone.utc)
        result = assess_bpr_pdf_artifact(submission(retrieved_at=earlier))
        self.assertIn(BPRPDFIntakeReason.RETRIEVED_BEFORE_PUBLICATION, result.reasons)

    def test_report_date_must_be_calendar_date_not_datetime(self):
        result = assess_bpr_pdf_artifact(submission(report_date=PUBLISHED))
        self.assertIn(BPRPDFIntakeReason.INVALID_REPORT_DATE, result.reasons)

    def test_source_uri_must_be_https(self):
        result = assess_bpr_pdf_artifact(submission(source_uri="http://www.cftc.gov/report.pdf"))
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_must_be_official_cftc_host(self):
        result = assess_bpr_pdf_artifact(submission(source_uri="https://cftc.gov.example.org/report.pdf"))
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_embedded_credentials(self):
        result = assess_bpr_pdf_artifact(submission(source_uri="https://user:pass@www.cftc.gov/report.pdf"))
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_explicit_default_https_port(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://www.cftc.gov:443/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_leading_whitespace_before_scheme(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri=" https://www.cftc.gov/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_embedded_tab_or_newline(self):
        malformed_uris = (
            "https://www.cftc.gov/rep\tort.pdf",
            "https://www.cftc.gov/rep\nort.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_non_ascii_whitespace_and_control_characters(self):
        malformed_uris = (
            "https://www.cftc.gov/report\u00a0.pdf",
            "https://www.cftc.gov/report\u0085.pdf",
            "https://www.cftc.gov/report\u200b.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_malformed_percent_escapes(self):
        malformed_uris = (
            "https://www.cftc.gov/report%.pdf",
            "https://www.cftc.gov/report%2.pdf",
            "https://www.cftc.gov/report%GG.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_well_formed_percent_encoded_path_data(self):
        valid_uris = (
            "https://www.cftc.gov/report%20october.pdf",
            "https://www.cftc.gov/report%C3%A9.pdf",
        )
        for source_uri in valid_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_empty_explicit_https_port(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://www.cftc.gov:/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_literal_backslashes(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://www.cftc.gov/reports\\\u005cmonthly.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_malformed_dns_hostname_labels(self):
        malformed_uris = (
            "https://www..cftc.gov/report.pdf",
            "https://-www.cftc.gov/report.pdf",
            "https://www-.cftc.gov/report.pdf",
            "https://www.cftc.gov../report.pdf",
            "https://www.cftc..gov/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_hostname_suffix_lookalikes(self):
        malformed_uris = (
            "https://notcftc.gov/report.pdf",
            "https://cftc.gov.evil/report.pdf",
            "https://reports.cftc.gov.evil/report.pdf",
            "https://cftc.gov-evil/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_official_cftc_apex_hostname(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://cftc.gov/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_case_insensitive_https_scheme_and_hostname(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="HTTPS://WWW.CFTC.GOV/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_root_dot_on_cftc_subdomain(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://reports.cftc.gov./report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_percent_encoded_hostname(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://%77ww.cftc.gov/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_single_dns_root_dot(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://www.cftc.gov./report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_dns_label_at_63_character_limit(self):
        label = "a" * 63
        result = assess_bpr_pdf_artifact(
            submission(source_uri=f"https://{label}.cftc.gov/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_dns_label_longer_than_63_characters(self):
        label = "a" * 64
        result = assess_bpr_pdf_artifact(
            submission(source_uri=f"https://{label}.cftc.gov/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_hostname_at_253_character_limit(self):
        prefix = ".".join(("a" * 63, "b" * 63, "c" * 63, "d" * 52))
        hostname = f"{prefix}.cftc.gov"
        self.assertEqual(len(hostname), 253)
        result = assess_bpr_pdf_artifact(
            submission(source_uri=f"https://{hostname}/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_accepts_253_character_hostname_with_root_dot(self):
        prefix = ".".join(("a" * 63, "b" * 63, "c" * 63, "d" * 52))
        hostname = f"{prefix}.cftc.gov."
        self.assertEqual(len(hostname), 254)
        result = assess_bpr_pdf_artifact(
            submission(source_uri=f"https://{hostname}/report.pdf")
        )
        self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_hostname_longer_than_253_characters(self):
        prefix = ".".join(("a" * 63, "b" * 63, "c" * 63, "d" * 53))
        hostname = f"{prefix}.cftc.gov"
        self.assertEqual(len(hostname), 254)
        result = assess_bpr_pdf_artifact(
            submission(source_uri=f"https://{hostname}/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_nonstandard_https_port(self):
        result = assess_bpr_pdf_artifact(
            submission(source_uri="https://www.cftc.gov:444/report.pdf")
        )
        self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_malformed_source_authorities_are_quarantined_without_raising(self):
        malformed_uris = (
            "https://[::1/report.pdf",
            "https://www.cftc.gov:not-a-port/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_filename_must_end_in_pdf(self):
        result = assess_bpr_pdf_artifact(submission(filename="report.csv"))
        self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_must_not_contain_path(self):
        result = assess_bpr_pdf_artifact(submission(filename="../report.pdf"))
        self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_source_id_and_dataset_id_must_be_nonempty(self):
        result = assess_bpr_pdf_artifact(submission(source_id=" ", dataset_id=""))
        self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_ID, result.reasons)
        self.assertIn(BPRPDFIntakeReason.INVALID_DATASET_ID, result.reasons)

    def test_license_notes_must_be_nonempty(self):
        result = assess_bpr_pdf_artifact(submission(license_notes=" "))
        self.assertIn(BPRPDFIntakeReason.INVALID_LICENSE_NOTES, result.reasons)

    def test_accepted_pdf_is_not_analysis_backtest_or_execution_eligible(self):
        result = assess_bpr_pdf_artifact(submission())
        self.assertFalse(result.analysis_eligible)
        self.assertFalse(result.backtest_eligible)
        self.assertFalse(result.execution_eligible)

    def test_rejected_pdf_is_not_analysis_backtest_or_execution_eligible(self):
        result = assess_bpr_pdf_artifact(submission(source_uri="file:///tmp/report.pdf"))
        self.assertFalse(result.analysis_eligible)
        self.assertFalse(result.backtest_eligible)
        self.assertFalse(result.execution_eligible)


    def test_source_uri_rejects_official_host_lookalikes_with_root_dot(self):
        malformed_uris = (
            "https://notcftc.gov./report.pdf",
            "https://cftc.gov.evil./report.pdf",
            "https://reports.cftc.gov.evil./report.pdf",
            "https://cftc.gov-evil./report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_multiple_trailing_dns_root_dots(self):
        malformed_uris = (
            "https://cftc.gov../report.pdf",
            "https://www.cftc.gov../report.pdf",
            "https://reports.cftc.gov../report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_empty_and_partial_userinfo_authorities(self):
        malformed_uris = (
            "https://@www.cftc.gov/report.pdf",
            "https://user:@www.cftc.gov/report.pdf",
            "https://:password@www.cftc.gov/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_encoded_or_ambiguous_userinfo_authorities(self):
        malformed_uris = (
            "https://user%40name@www.cftc.gov/report.pdf",
            "https://user%3Aname@www.cftc.gov/report.pdf",
            "https://user%40name:pass%3Aword@www.cftc.gov/report.pdf",
            "https://user@@www.cftc.gov/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_authority_host_confusion(self):
        malformed_uris = (
            "https://www.cftc.gov@evil.example/report.pdf",
            "https://evil.example@www.cftc.gov/report.pdf",
            "https://www.cftc.gov%40evil.example/report.pdf",
            "https://www.cftc.gov%2fevil.example/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_missing_or_ambiguous_scheme_authority_separators(self):
        malformed_uris = (
            "https:///www.cftc.gov/report.pdf",
            "https:////www.cftc.gov/report.pdf",
            "https:/www.cftc.gov/report.pdf",
            "//www.cftc.gov/report.pdf",
            "ftp://www.cftc.gov/report.pdf",
            "http://www.cftc.gov/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_accepts_case_insensitive_https_scheme(self):
        valid_uris = (
            "HTTPS://www.cftc.gov/report.pdf",
            "HtTpS://www.cftc.gov/report.pdf",
        )
        for source_uri in valid_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_non_default_and_out_of_range_https_ports(self):
        malformed_uris = (
            "https://www.cftc.gov:0/report.pdf",
            "https://www.cftc.gov:1/report.pdf",
            "https://www.cftc.gov:442/report.pdf",
            "https://www.cftc.gov:444/report.pdf",
            "https://www.cftc.gov:65535/report.pdf",
            "https://www.cftc.gov:65536/report.pdf",
            "https://www.cftc.gov:-1/report.pdf",
            "https://www.cftc.gov:443junk/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_accepts_implicit_and_explicit_default_https_port(self):
        valid_uris = (
            "https://www.cftc.gov/report.pdf",
            "https://www.cftc.gov:443/report.pdf",
        )
        for source_uri in valid_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertNotIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)



    def test_source_uri_rejects_ip_literal_and_numeric_host_authorities(self):
        malformed_uris = (
            "https://127.0.0.1/report.pdf",
            "https://192.0.2.1./report.pdf",
            "https://[::1]/report.pdf",
            "https://[2001:db8::1]/report.pdf",
            "https://[::ffff:192.0.2.1]/report.pdf",
            "https://[fe80::1%25eth0]/report.pdf",
            "https://www.cftc.gov.192.0.2.1/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_source_uri_rejects_noncanonical_numeric_ipv4_authorities(self):
        malformed_uris = (
            "https://2130706433/report.pdf",
            "https://0177.0.0.1/report.pdf",
            "https://0x7f000001/report.pdf",
            "https://127.1/report.pdf",
            "https://127.0.1/report.pdf",
            "https://0/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)

    def test_source_uri_rejects_ipvfuture_and_malformed_bracketed_hosts(self):
        malformed_uris = (
            "https://[v1.fe80::]/report.pdf",
            "https://[vF.a:b:c]/report.pdf",
            "https://[::ffff:192.0.2.1.]/report.pdf",
            "https://[2001:db8::1%25]/report.pdf",
        )
        for source_uri in malformed_uris:
            with self.subTest(source_uri=source_uri):
                result = assess_bpr_pdf_artifact(submission(source_uri=source_uri))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_SOURCE_URI, result.reasons)


    def test_filename_rejects_unix_windows_and_unc_path_forms(self):
        unsafe_filenames = (
            "../report.pdf",
            "reports/report.pdf",
            "C:\\reports\\report.pdf",
            "\\\\server\\share\\report.pdf",
            "folder\\..\\report.pdf",
        )
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_extension_is_case_insensitive_and_must_be_terminal(self):
        valid_result = assess_bpr_pdf_artifact(submission(filename="BPR-October-2026.PDF"))
        self.assertNotIn(BPRPDFIntakeReason.INVALID_FILENAME, valid_result.reasons)

        unsafe_filenames = ("report.pdf.exe", "report.pdf ", "report.csv", ".pdf", " report.pdf", "report\n.pdf", "report\x00.pdf")
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)


    def test_filename_rejects_unicode_control_and_format_characters(self):
        unsafe_filenames = (
            "report\u0085.pdf",
            "report\u200b.pdf",
            "report\u202e.pdf",
            "\ufeffreport.pdf",
        )
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_preserves_legitimate_unicode_letters(self):
        result = assess_bpr_pdf_artifact(submission(filename="BPR-Résumé-2026.pdf"))
        self.assertNotIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)


    def test_filename_rejects_windows_reserved_device_names(self):
        reserved_filenames = (
            "CON.pdf", "con.PDF", "PRN.pdf", "AUX.pdf", "NUL.pdf",
            "COM1.pdf", "COM9.pdf", "LPT1.pdf", "LPT9.pdf",
            "COM¹.pdf", "LPT².PDF",
        )
        for filename in reserved_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_rejects_windows_invalid_characters(self):
        unsafe_filenames = (
            "report:name.pdf", "report*name.pdf", "report?name.pdf",
            'report"name.pdf', "report<name.pdf", "report>name.pdf",
            "report|name.pdf",
        )
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_rejects_windows_trailing_dot_or_space_in_stem(self):
        unsafe_filenames = ("report .pdf", "report..pdf", "report. .pdf")
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_rejects_reserved_names_after_windows_trimming(self):
        unsafe_filenames = ("CON .pdf", "NUL..pdf", "COM1 .PDF", "LPT3..pdf")
        for filename in unsafe_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertEqual(result.status, BPRPDFIntakeStatus.QUARANTINED)
                self.assertIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)

    def test_filename_accepts_non_reserved_similar_names(self):
        valid_filenames = ("CONSOLE.pdf", "COM0.pdf", "COM10.pdf", "LPT0.pdf", "REPORT-NUL.pdf", "report 2026.pdf")
        for filename in valid_filenames:
            with self.subTest(filename=filename):
                result = assess_bpr_pdf_artifact(submission(filename=filename))
                self.assertNotIn(BPRPDFIntakeReason.INVALID_FILENAME, result.reasons)


if __name__ == "__main__":
    unittest.main()
