"""SignalHire synchronous Person API adapter (withoutWaterfall mode)."""
from typing import Any, Dict, Iterable

from ..base_provider import BaseProvider, ProviderResult
from ..result_normalizer import normalize_fields


class SignalHireProvider(BaseProvider):
    name = "signalhire"
    endpoint = "https://www.signalhire.com/api/v1/candidate/search"
    fields = frozenset({"email", "phone", "company", "job_title"})
    min_interval = 12.0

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
        candidate = dict(candidate)
        experience = candidate.get("experience")
        if isinstance(experience, list):
            current_job = next((job for job in experience
                                if isinstance(job, dict) and job.get("current")), None)
            if current_job is None:
                current_job = next((job for job in experience if isinstance(job, dict)), {})
            if isinstance(current_job, dict):
                candidate.setdefault("job_title", current_job.get("position"))
                candidate.setdefault("company_name", current_job.get("company"))
        candidate["job_title"] = candidate.get("job_title") or candidate.get("title") or candidate.get("headLine")
        socials = candidate.get("social")
        if isinstance(socials, list):
            for social in socials:
                if isinstance(social, dict) and social.get("type") == "li":
                    candidate.setdefault("linkedin_url", social.get("link"))
                    break
        fields = normalize_fields(candidate, self.name, 0.76)
        if isinstance(contacts, list):
            for contact in contacts:
                if not isinstance(contact, dict):
                    continue
                kind = str(contact.get("type") or "").lower()
                field_name = "email" if kind == "email" else "phone" if kind == "phone" else None
                field_value = fields.get(field_name) if field_name else None
                rating = contact.get("rating")
                if field_value and isinstance(rating, (int, float)):
                    field_value.confidence = min(0.82, max(0.0, float(rating) / 100 * 0.82))
                    field_value.verification_status = "unverified"
        return ProviderResult(fields=fields, metadata={"status": item.get("status")})
