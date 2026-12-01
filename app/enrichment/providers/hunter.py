"""Hunter Email Finder adapter."""
from typing import Any, Dict, Iterable

from ..base_provider import BaseProvider, ProviderResult
from ..result_normalizer import normalize_fields


class HunterProvider(BaseProvider):
    name = "hunter"
    endpoint = "https://api.hunter.io/v2/email-finder"
    fields = frozenset({"email"})\n    min_interval = 1 / 15

    def search(self, lead: Dict[str, Any], missing_fields: Iterable[str]) -> ProviderResult:
        if "email" not in set(missing_fields):
            return ProviderResult()
        name = str(lead.get("full_name") or "").split()
        domain = str(lead.get("company_domain") or "").strip()
        if not domain:
            website = str(lead.get("website") or "").strip()
            domain = website.split("://")[-1].split("/")[0].removeprefix("www.")
        if len(name) < 2 or not domain:
            return ProviderResult()
        payload = self.request_json("GET", self.endpoint, params={
            "domain": domain, "first_name": name[0], "last_name": name[-1],
            "api_key": self.api_key,
        })
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            return ProviderResult(error="malformed response")
        data = payload["data"]
        status = str(data.get("verification", {}).get("status", "unverified"))
        fields = normalize_fields(data, self.name, 0.82, status)
        return ProviderResult(fields=fields, metadata={"confidence": data.get("score")})
