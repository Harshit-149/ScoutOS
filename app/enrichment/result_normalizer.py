"""Defensive normalization for heterogeneous provider responses."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional

from .base_provider import FieldValue

EMAIL_RE = re.compile(r"^[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?(?:\.[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?)+$", re.I)


def first_text(*values: Any) -> Optional[str]:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item.strip():
                    return item.strip()
    return None


def normalize_fields(raw: Any, source: str, confidence: float = 0.65,
                     email_status: str = "unverified") -> Dict[str, FieldValue]:
    if not isinstance(raw, dict):
        return {}
    company = raw.get("company")
    company_data = company if isinstance(company, dict) else {}
    organization = raw.get("organization")
    organization_data = organization if isinstance(organization, dict) else {}
    pairs = {
        "email": first_text(raw.get("email"), raw.get("work_email"), raw.get("workEmail"),
                            raw.get("personal_email"), raw.get("personalEmail")),
        "phone": first_text(raw.get("phone"), raw.get("phones"), raw.get("phone_number")),
        "full_name": first_text(raw.get("full_name"), raw.get("fullName"), raw.get("name")),
        "first_name": first_text(raw.get("first_name"), raw.get("firstName")),
        "last_name": first_text(raw.get("last_name"), raw.get("lastName")),
        "company": first_text(raw.get("company_name"), raw.get("organization_name"),
                              company_data.get("name"), organization_data.get("name"),
                              raw.get("company")),
        "company_domain": first_text(raw.get("company_domain"), raw.get("domain"),
                                     company_data.get("domain"), organization_data.get("domain"),
                                     organization_data.get("primary_domain")),
        "job_title": first_text(raw.get("job_title"), raw.get("title"), raw.get("headline")),
        "linkedin_url": first_text(raw.get("linkedin_url"), raw.get("linkedinUrl"),
                                   raw.get("url")),
    }
    results: Dict[str, FieldValue] = {}
    for key, value in pairs.items():
        if value is None:
            continue
        if key == "email":
            value = value.strip().lower()
            if not EMAIL_RE.fullmatch(value):
                continue
            status = str(raw.get("email_status") or raw.get("workEmailStatus") or email_status).lower()
            status_map = {"valid": "verified", "deliverable": "verified",
                          "accept_all": "risky", "catch_all": "risky",
                          "undeliverable": "invalid"}
            status = status_map.get(status, status)
            if status not in {"verified", "unverified", "risky", "invalid", "unknown"}:
                status = "unverified"
        elif key == "phone":
            digits = re.sub(r"\D", "", value)
            if not 7 <= len(digits) <= 15:
                continue
            status = "unknown"
        else:
            status = "unknown"
        results[key] = FieldValue(value=value, source=source, confidence=confidence,
                                  verification_status=status)
    if not results.get("full_name") and (results.get("first_name") or results.get("last_name")):
        name = " ".join(x.value for x in
                        (results.get("first_name"), results.get("last_name")) if x)
        results["full_name"] = FieldValue(name, source, confidence)
    return results


def missing_fields(lead: Dict[str, Any], required: Iterable[str]) -> set[str]:
    return {name for name in required if not lead.get(name)}
