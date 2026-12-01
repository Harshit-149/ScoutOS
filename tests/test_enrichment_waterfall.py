"""Offline tests for the provider waterfall and response adapters."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.enrichment.base_provider import FieldValue, ProviderResult
from app.enrichment.providers.apollo import ApolloProvider
from app.enrichment.providers.contactout import ContactOutProvider
from app.enrichment.providers.hunter import HunterProvider
from app.enrichment.providers.signalhire import SignalHireProvider
from app.enrichment.result_normalizer import normalize_fields
from app.enrichment.verification import VerificationEngine
from app.enrichment.waterfall import WaterfallEnricher
from app.scrapers.enrichment import LeadEnricher


class StubProvider:
    def __init__(self, name, fields, result=None, error=None, enabled=True):
        self.name = name
        self.fields = set(fields)
        self.result = result or ProviderResult()
        self.error = error
        self.enabled = enabled
        self.calls = []

    def supports(self, missing):
        return self.enabled and bool(self.fields.intersection(missing))

    def search(self, lead, missing):
        self.calls.append(set(missing))
        if self.error:
            raise RuntimeError(self.error)
        return self.result


def value(value, source, confidence=0.82, status="unverified"):
    return FieldValue(value=value, source=source, confidence=confidence,
                      verification_status=status)


class WaterfallTests(unittest.TestCase):
    def make_waterfall(self, providers, **kwargs):
        return WaterfallEnricher(providers=providers, verification_enabled=False, **kwargs)

    def test_sequential_field_aware_fallback(self):
        apollo = StubProvider("apollo", {"email", "phone"}, ProviderResult(
            fields={"email": value("jane@example.org", "apollo")}))
        hunter = StubProvider("hunter", {"email"}, ProviderResult())
        signalhire = StubProvider("signalhire", {"phone"}, ProviderResult(
            fields={"phone": value("+14155550123", "signalhire")}))
        waterfall = self.make_waterfall([apollo, hunter, signalhire])
        result = waterfall.enrich({"full_name": "Jane Doe", "linkedin_url": "https://linkedin.com/in/jane"})
        self.assertEqual(result["email"], "jane@example.org")
        self.assertEqual(result["phone"], "+14155550123")
        self.assertEqual(apollo.calls, [{"email", "phone"}])
        self.assertEqual(hunter.calls, [])
        self.assertEqual(signalhire.calls, [{"phone"}])
        self.assertEqual(result["field_provenance"]["phone"]["source"], "signalhire")

    def test_early_stop_when_required_fields_are_filled(self):
        first = StubProvider("apollo", {"email", "phone"}, ProviderResult(fields={
            "email": value("jane@example.org", "apollo"),
            "phone": value("+14155550123", "apollo"),
        }))
        later = StubProvider("hunter", {"email"}, ProviderResult())
        result = self.make_waterfall([first, later]).enrich({"full_name": "Jane Doe"})
        self.assertEqual(result["enrichment_provider_calls"], 1)
        self.assertEqual(later.calls, [])

    def test_provider_failure_falls_through(self):
        broken = StubProvider("apollo", {"email"}, error="timeout")
        fallback = StubProvider("hunter", {"email"}, ProviderResult(fields={
            "email": value("jane@example.org", "hunter"),
        }))
        result = self.make_waterfall([broken, fallback], required_fields=("email",)).enrich(
            {"full_name": "Jane Doe"})
        self.assertEqual(result["email"], "jane@example.org")
        self.assertEqual(len(fallback.calls), 1)

    def test_higher_quality_existing_email_is_not_overwritten(self):
        provider = StubProvider("contactout", {"email", "phone"}, ProviderResult(fields={
            "email": value("other@example.org", "contactout", 0.78),
            "phone": value("+14155550123", "contactout"),
        }))
        result = self.make_waterfall([provider]).enrich({
            "full_name": "Jane Doe", "email": "jane@example.org",
            "email_verified": True, "email_score": 98,
        })
        self.assertEqual(result["email"], "jane@example.org")
        self.assertEqual(result["phone"], "+14155550123")
        self.assertTrue(result["enrichment_conflicts"])

    def test_maximum_provider_calls_is_respected(self):
        providers = [StubProvider(f"p{i}", {"email"}, ProviderResult()) for i in range(4)]
        result = self.make_waterfall(providers, max_providers_per_lead=2,
                                     required_fields=("email",)).enrich({"full_name": "Jane Doe"})
        self.assertEqual(result["enrichment_provider_calls"], 2)
        self.assertEqual(sum(len(p.calls) for p in providers), 2)

    def test_cache_avoids_repeated_lookup_and_returns_cached_value(self):
        provider = StubProvider("apollo", {"email"}, ProviderResult(fields={
            "email": value("jane@example.org", "apollo"),
        }))
        waterfall = self.make_waterfall([provider], required_fields=("email",))
        lead = {"full_name": "Jane Doe", "company_domain": "example.org"}
        first = waterfall.enrich(lead)
        second = waterfall.enrich(lead)
        self.assertEqual(first["email"], second["email"])
        self.assertEqual(len(provider.calls), 1)

    def test_disabled_provider_is_skipped(self):
        disabled = StubProvider("apollo", {"email"}, ProviderResult(), enabled=False)
        result = self.make_waterfall([disabled], required_fields=("email",)).enrich(
            {"full_name": "Jane Doe"})
        self.assertEqual(disabled.calls, [])
        self.assertEqual(result["enrichment_provider_calls"], 0)

    def test_provider_order_and_missing_credentials_are_configurable(self):
        env = {"ENRICHMENT_PROVIDER_ORDER": "hunter,apollo",
               "HUNTER_API_KEY": "test-key", "APOLLO_API_KEY": ""}
        with patch.dict(os.environ, env, clear=True):
            waterfall = WaterfallEnricher.from_env()
            self.assertEqual([p.name for p in waterfall.providers], ["hunter", "apollo"])
            self.assertTrue(waterfall.providers[0].enabled)
            self.assertFalse(waterfall.providers[1].enabled)
            waterfall.providers[0].client.close()

    def test_website_scraper_blocks_private_ip_targets(self):
        enricher = LeadEnricher()
        private = [(2, 1, 6, "", ("127.0.0.1", 80))]
        public = [(2, 1, 6, "", ("93.184.216.34", 80))]
        with patch("app.scrapers.enrichment.socket.getaddrinfo", return_value=private):
            self.assertFalse(enricher._is_public_http_url("http://example.org"))
        with patch("app.scrapers.enrichment.socket.getaddrinfo", return_value=public):
            self.assertTrue(enricher._is_public_http_url("http://example.org"))

    def test_normalizer_handles_malformed_types(self):
        self.assertEqual(normalize_fields(["unexpected"], "apollo"), {})
        self.assertNotIn("email", normalize_fields({"email": ["not-an-email"]}, "apollo"))

    def test_verification_never_marks_unvalidated_email_verified(self):
        check = VerificationEngine(smtp_enabled=False)
        self.assertEqual(check.verify_email("not-an-email")["status"], "invalid")
        self.assertEqual(check.verify_phone("abc")["status"], "invalid")
        mx_record = SimpleNamespace(preference=10, exchange="mx.example.org.")
        with patch("app.enrichment.verification.dns.resolver.Resolver.resolve",
                   return_value=[mx_record]):
            self.assertEqual(check.verify_email("jane@example.org")["status"], "unverified")


class ProviderAdapterTests(unittest.TestCase):
    def client_for(self, handler):
        return httpx.Client(transport=httpx.MockTransport(handler))

    def test_apollo_uses_official_match_endpoint_and_auth_header(self):
        seen = {}
        def handler(request):
            seen["url"] = str(request.url)
            seen["key"] = request.headers.get("x-api-key")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"person": {"name": "Jane Doe",
                "email": "jane@example.org", "match_confidence": "high"}})
        provider = ApolloProvider("test-key", self.client_for(handler))
        result = provider.search({"full_name": "Jane Doe", "company_domain": "example.org"}, {"email"})
        self.assertEqual(seen["key"], "test-key")
        self.assertTrue(seen["url"].endswith("/api/v1/people/match?reveal_personal_emails=false&reveal_phone_number=false"))
        self.assertEqual(result.fields["email"].source, "apollo")

    def test_hunter_email_finder_normalizes_documented_response(self):
        def handler(request):
            self.assertEqual(request.url.path, "/v2/email-finder")
            self.assertEqual(request.url.params["domain"], "example.org")
            return httpx.Response(200, json={"data": {"email": "jane@example.org",
                "score": 92, "verification": {"status": "valid"}}})
        provider = HunterProvider("test-key", self.client_for(handler))
        result = provider.search({"full_name": "Jane Doe", "company_domain": "example.org"}, {"email"})
        self.assertEqual(result.fields["email"].value, "jane@example.org")

    def test_signalhire_sync_candidate_contact_normalization(self):
        def handler(request):
            data = json.loads(request.content)
            self.assertEqual(data["withoutWaterfall"], True)
            return httpx.Response(200, json=[{"status": "success", "candidate": {
                "fullName": "Jane Doe", "headLine": "CEO", "contacts": [
                    {"type": "email", "value": "jane@example.org"},
                    {"type": "phone", "value": "+14155550123"},
                ]}}])
        provider = SignalHireProvider("test-key", self.client_for(handler))
        result = provider.search({"linkedin_url": "https://linkedin.com/in/jane"}, {"email", "phone"})
        self.assertEqual(result.fields["email"].value, "jane@example.org")
        self.assertEqual(result.fields["job_title"].value, "CEO")

    def test_contactout_requests_only_missing_fields(self):
        def handler(request):
            data = json.loads(request.content)
            self.assertEqual(data["include"], ["phone"])
            return httpx.Response(200, json={"profile": {
                "email": ["personal@example.org"], "workEmail": "jane@example.org",
                "workEmailStatus": "Verified", "phone": ["+14155550123"],
            }})
        provider = ContactOutProvider("test-key", self.client_for(handler))
        result = provider.search({"linkedin_url": "https://linkedin.com/in/jane"}, {"phone"})
        self.assertEqual(result.fields["email"].value, "jane@example.org")
        self.assertEqual(result.fields["phone"].value, "+14155550123")


if __name__ == "__main__":
    unittest.main()
