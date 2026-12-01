"""SignalHire synchronous Person API adapter (withoutWaterfall mode)."""
from typing import Any, Dict, Iterable

from ..base_provider import BaseProvider, ProviderResult
from ..result_normalizer import normalize_fields


class SignalHireProvider(BaseProvider):
    name = "signalhire"
    endpoint = "https://www.signalhire.com/api/v1/candidate/search"
    fields = frozenset({"email", "phone", "company", "job_title"})

    def search(self, lead: Dict[str, Any], missing_fields: Iterable[str]) -> ProviderResult:
        linkedin = lead.get("linkedin_url")
        if not isinstance(linkedin, str) or "linkedin.com/in/" not in linkedin.lower():
            return ProviderResult()
        payload = self.request_json("POST", self.endpoint,
                                    headers={"apikey": self.api_key, "content-type": "application/json"},
                                    json={"items": [linkedin], "withoutWaterfall": True})
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            return ProviderResult(error="malformed response")
        item = payload[0]
        candidate = item.get("candidate")
        if item.get("status") != "success" or not isinstance(candidate, dict):
            return ProviderResult()
        # Candidate contacts can be a list of typed values; adapt defensively.
        contacts = candidate.get("contacts")
        if isinstance(contacts, list):
            mapped: Dict[str, Any] = dict(candidate)
            for contact in contacts:
                if not isinstance(contact, dict):
                    continue
                kind = str(contact.get("type") or contact.get("name") or "").lower()
                value = contact.get("value") or contact.get("contact")
                if "email" in kind and value:
                    mapped.setdefault("email", value)
                elif ("phone" in kind or "mobile" in kind) and value:
                    mapped.setdefault("phone", value)
            candidate = mapped
        candidate = dict(candidate)\n        candidate["job_title"] = candidate.get("job_title") or candidate.get("title") or candidate.get("headLine")\n        fields = normalize_fields(candidate, self.name, 0.76
        return ProviderResult(fields=fields, metadata={"status": item.get("status")})
