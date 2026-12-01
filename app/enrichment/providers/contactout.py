"""ContactOut People Enrich API adapter."""
from typing import Any, Dict, Iterable

from ..base_provider import BaseProvider, ProviderResult
from ..result_normalizer import normalize_fields


class ContactOutProvider(BaseProvider):
    name = "contactout"
    endpoint = "https://api.contactout.com/v1/people/enrich"
    fields = frozenset({"email", "phone", "full_name", "company", "company_domain", "job_title"})

    def search(self, lead: Dict[str, Any], missing_fields: Iterable[str]) -> ProviderResult:
        missing = set(missing_fields)
        body: Dict[str, Any] = {"include": []}
        for key in ("linkedin_url", "full_name", "first_name", "last_name", "job_title"):
            value = lead.get(key)
            if isinstance(value, str) and value.strip():
                body[key] = value.strip()
        if lead.get("company"):
            body["company"] = [str(lead["company"])]
        domain = lead.get("company_domain")
        if not domain and lead.get("website"):
            domain = str(lead["website"]).split("://")[-1].split("/")[0].removeprefix("www.")
        if domain:
            body["company_domain"] = [str(domain)]
        if "email" in missing:
            body["include"].append("work_email")
        if "phone" in missing:
            body["include"].append("phone")
        has_id = body.get("linkedin_url") or (body.get("full_name") and
                 (body.get("company") or body.get("company_domain")))
        if not has_id or not body["include"]:
            return ProviderResult()
        payload = self.request_json("POST", self.endpoint,
                                    headers={"token": self.api_key,
                                             "accept": "application/json",
                                             "content-type": "application/json"},
                                    json=body)
        if not isinstance(payload, dict) or not isinstance(payload.get("profile"), dict):
            return ProviderResult(error="malformed response")
        profile = payload["profile"]
        fields = normalize_fields(profile, self.name, 0.78,
                                  str(profile.get("workEmailStatus") or "unverified"))
        if "workEmail" in profile and "email" not in profile:
            fields.update(normalize_fields({"email": profile["workEmail"],
                                            "email_status": profile.get("workEmailStatus")},
                                           self.name, 0.82,
                                           str(profile.get("workEmailStatus") or "unverified")))
        return ProviderResult(fields=fields)
