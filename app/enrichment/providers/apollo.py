"""Apollo People Enrichment adapter (documented people/match endpoint)."""
from typing import Any, Dict, Iterable

from ..base_provider import BaseProvider, ProviderResult
from ..result_normalizer import normalize_fields


class ApolloProvider(BaseProvider):
    name = "apollo"
    endpoint = "https://api.apollo.io/api/v1/people/match"
    fields = frozenset({"email", "phone", "company", "company_domain", "job_title"})

    def search(self, lead: Dict[str, Any], missing_fields: Iterable[str]) -> ProviderResult:
        missing = set(missing_fields)
        body: Dict[str, Any] = {}
        for key, target in (("full_name", "name"), ("first_name", "first_name"),
                            ("last_name", "last_name"), ("company_domain", "domain"),
                            ("company", "organization_name"), ("linkedin_url", "linkedin_url")):
            value = lead.get(key)
            if isinstance(value, str) and value.strip():
                body[target] = value.strip()
        if not any(k in body for k in ("name", "first_name", "linkedin_url", "email")):
            return ProviderResult()
        params = {"reveal_personal_emails": str("email" in missing).lower(),
                  # Phone reveal is asynchronous and requires polling; this CLI adapter
                  # does not claim a phone result unless Apollo returns it synchronously.
                  "reveal_phone_number": "false"}
        payload = self.request_json("POST", self.endpoint,
                                    headers={"x-api-key": self.api_key,
                                             "accept": "application/json",
                                             "content-type": "application/json",
                                             "cache-control": "no-cache"},
                                    params=params, json=body)
        if not isinstance(payload, dict):
            return ProviderResult(error="malformed response")
        person = payload.get("person")
        if not isinstance(person, dict):
            return ProviderResult(metadata={"match_confidence": payload.get("match_confidence")})
        confidence = {"high": 0.82, "medium": 0.68, "low": 0.45}.get(
            str(person.get("match_confidence") or payload.get("match_confidence") or "").lower(), 0.62)
        fields = normalize_fields(person, self.name, confidence)
        return ProviderResult(fields=fields, metadata={"match_confidence": person.get("match_confidence")})
