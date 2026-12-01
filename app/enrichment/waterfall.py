"""Field-aware, sequential enrichment orchestration."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

from .base_provider import BaseProvider, FieldValue
from .providers.apollo import ApolloProvider
from .providers.contactout import ContactOutProvider
from .providers.hunter import HunterProvider
from .providers.signalhire import SignalHireProvider
from .scoring import score_field
from .verification import VerificationEngine

logger = logging.getLogger(__name__)
DEFAULT_ORDER = ("apollo", "hunter", "signalhire", "contactout")
PROVIDERS = {"apollo": ApolloProvider, "hunter": HunterProvider,
             "signalhire": SignalHireProvider, "contactout": ContactOutProvider}


def _bool_env(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


class WaterfallEnricher:
    """Run enabled providers in priority order, querying fields below quality threshold."""

    def __init__(self, providers: Optional[List[BaseProvider]] = None,
                 required_fields: Optional[Iterable[str]] = None,
                 max_providers_per_lead: int = 4, min_confidence: float = 0.78,
                 verification: Optional[VerificationEngine] = None,
                 verification_enabled: bool = True, cache_enabled: bool = True):
        self.client: Optional[httpx.Client] = None
        if providers is None:
            providers, self.client = self._providers_from_env()
        self.providers = providers
        self.required_fields = tuple(required_fields or ("email", "phone"))
        self.max_providers_per_lead = max(1, max_providers_per_lead)
        self.min_confidence = min(1.0, max(0.0, min_confidence))
        self.verification_enabled = verification_enabled
        self.cache_enabled = cache_enabled
        self.verification = verification or VerificationEngine(smtp_enabled=verification_enabled)
        self._cache: Dict[str, Dict[str, FieldValue]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, api_key_overrides: Optional[Dict[str, str]] = None) -> "WaterfallEnricher":
        timeout = _bounded_int("ENRICHMENT_TIMEOUT", 15, 1, 60)
        retries = _bounded_int("ENRICHMENT_MAX_RETRIES", 2, 0, 5)
        order = [item.strip().lower() for item in os.getenv(
            "ENRICHMENT_PROVIDER_ORDER", ",".join(DEFAULT_ORDER)).split(",") if item.strip()]
        client = httpx.Client(limits=httpx.Limits(max_connections=10, max_keepalive_connections=5))
        providers = []
        for name in order:
            provider_cls = PROVIDERS.get(name)
            if provider_cls is None:
                logger.warning("Unknown provider in enrichment order: %s", name)
                continue
            key = (api_key_overrides or {}).get(name) or os.getenv(f"{name.upper()}_API_KEY", "")
            provider = provider_cls(key, client, timeout=timeout, max_retries=retries)
            provider.enabled = _bool_env(f"ENRICHMENT_{name.upper()}_ENABLED", True) and bool(key.strip())
            providers.append(provider)
        required = tuple(item.strip() for item in os.getenv(
            "ENRICHMENT_REQUIRED_FIELDS", "email,phone").split(",")
                         if item.strip() in {"email", "phone", "company", "job_title"})
        try:
            min_confidence = max(0.0, min(1.0, float(os.getenv("ENRICHMENT_MIN_CONFIDENCE", "0.78"))))
        except ValueError:
            min_confidence = 0.78
        return cls(
            providers=providers,
            required_fields=required or ("email", "phone"),
            max_providers_per_lead=_bounded_int("ENRICHMENT_MAX_PROVIDERS_PER_LEAD", 4, 1, 20),
            min_confidence=min_confidence,
            verification_enabled=_bool_env("ENRICHMENT_VERIFICATION_ENABLED", True),
            cache_enabled=_bool_env("ENRICHMENT_CACHE_ENABLED", True),
        )

    def _providers_from_env(self) -> Tuple[List[BaseProvider], httpx.Client]:
        timeout = _bounded_int("ENRICHMENT_TIMEOUT", 15, 1, 60)
        retries = _bounded_int("ENRICHMENT_MAX_RETRIES", 2, 0, 5)
        order = [item.strip().lower() for item in os.getenv(
            "ENRICHMENT_PROVIDER_ORDER", ",".join(DEFAULT_ORDER)).split(",") if item.strip()]
        client = httpx.Client(limits=httpx.Limits(max_connections=10, max_keepalive_connections=5))
        providers = []
        for name in order:
            provider_cls = PROVIDERS.get(name)
            if provider_cls is None:
                logger.warning("Unknown provider in enrichment order: %s", name)
                continue
            key = os.getenv(f"{name.upper()}_API_KEY", "")
            provider = provider_cls(key, client, timeout=timeout, max_retries=retries)
            provider.enabled = _bool_env(f"ENRICHMENT_{name.upper()}_ENABLED", True) and bool(key.strip())
            providers.append(provider)
        return providers, client

    def enrich(self, lead: Dict[str, Any]) -> Dict[str, Any]:
        result = dict(lead)
        raw_provenance = result.get("field_provenance")
        provenance = dict(raw_provenance) if isinstance(raw_provenance, dict) else {}
        raw_conflicts = result.get("enrichment_conflicts")
        conflicts = list(raw_conflicts) if isinstance(raw_conflicts, list) else []
        raw_usage = result.get("enrichment_provider_usage")
        usage = list(raw_usage) if isinstance(raw_usage, list) else []
        fields: Dict[str, FieldValue] = {}
        for key in ("email", "phone"):
            value = result.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            status = "unknown"
            if key == "email":
                status = "verified" if result.get("email_verified") else "unverified"
            confidence = (float(result.get("email_score") or 0) / 100
                          if key == "email" and result.get("email_score") else
                          0.94 if status == "verified" else 0.72)
            fields[key] = FieldValue(value=value, source=str(result.get(f"{key}_source") or "native"),
                                     confidence=confidence, verification_status=status)
            provenance.setdefault(key, {"source": fields[key].source, "confidence": confidence,
                                        "verification_status": status,
                                        "retrieved_at": fields[key].retrieved_at})

        cache_key = self._cache_key(result)
        if self.cache_enabled:
            with self._lock:
                cached = dict(self._cache.get(cache_key, {}))
            for key, item in cached.items():
                if key not in fields:
                    fields[key] = item
                    result[key] = item.value
                    provenance[key] = {"source": item.source, "confidence": item.confidence,
                                       "verification_status": item.verification_status,
                                       "retrieved_at": item.retrieved_at}

        calls = 0
        for provider in self.providers:
            missing = {name for name in self.required_fields
                       if self._quality(fields.get(name)) < self.min_confidence}
            if not missing:
                break
            if calls >= self.max_providers_per_lead:
                break
            if not provider.supports(missing):
                continue
            calls += 1
            requested = sorted(missing)
            retrieved_at = datetime.now(timezone.utc).isoformat()
            try:
                response = provider.search(result, missing)
            except Exception as exc:
                logger.warning("Enrichment provider %s failed (%s)", provider.name, type(exc).__name__)
                usage.append({"provider": provider.name, "requested_fields": requested,
                              "status": "error", "error_type": type(exc).__name__,
                              "retrieved_at": retrieved_at})
                continue
            if not response:
                usage.append({"provider": provider.name, "requested_fields": requested,
                              "status": "empty", "retrieved_at": retrieved_at})
                continue
            if response.error:
                logger.warning("Enrichment provider %s returned %s", provider.name, response.error)
                usage.append({"provider": provider.name, "requested_fields": requested,
                              "status": "error", "retrieved_at": retrieved_at})
                continue
            usage.append({"provider": provider.name, "requested_fields": requested,
                          "returned_fields": sorted(response.fields),
                          "metadata": response.metadata, "status": "success",
                          "retrieved_at": retrieved_at})
            for name, candidate in response.fields.items():
                if name not in {"email", "phone", "full_name", "first_name", "last_name",
                                "company", "company_domain", "job_title", "linkedin_url"}:
                    continue
                current = fields.get(name)
                if current and str(current.value).casefold() == str(candidate.value).casefold():
                    current.confidence = min(1.0, current.confidence + 0.05)
                    if name in provenance:
                        provenance[name]["confidence"] = current.confidence
                        provenance[name]["agreement_count"] = int(
                            provenance[name].get("agreement_count", 0)) + 1
                    continue
                if current and self._quality(candidate) <= self._quality(current):
                    if name in {"email", "phone"}:
                        conflicts.append({"field": name, "kept_source": current.source,
                                          "candidate_source": candidate.source})
                    continue
                fields[name] = candidate
                result[name] = candidate.value
                provenance[name] = {"source": candidate.source, "confidence": candidate.confidence,
                                     "verification_status": candidate.verification_status,
                                     "retrieved_at": candidate.retrieved_at}
                if name == "email":
                    result["email_source"] = candidate.source
                    result["email_score"] = round(candidate.confidence * 100)
                elif name == "phone":
                    result["phone_source"] = candidate.source
            if self.cache_enabled:
                with self._lock:
                    self._cache[cache_key] = dict(fields)

        if self.verification_enabled:
            email = fields.get("email")
            if email and email.source != "native":
                provider_status = email.verification_status
                outcome = self.verification.verify_email(str(email.value))
                result["email_provider_verification_status"] = provider_status
                result["email_verification_status"] = outcome["status"]
                result["email_verification_reason"] = outcome["reason"]
                result["email_verified"] = outcome["status"] == "verified"
                if outcome["status"] in {"verified", "risky", "invalid"}:
                    email.verification_status = outcome["status"]
                elif provider_status in {"verified", "risky", "invalid"}:
                    email.verification_status = provider_status
                else:
                    email.verification_status = outcome["status"]
                provenance["email"] = {"source": email.source, "confidence": email.confidence,
                                       "verification_status": email.verification_status,
                                       "retrieved_at": email.retrieved_at}
            if result.get("phone"):
                phone_check = self.verification.verify_phone(str(result["phone"]))
                result["phone_verification_status"] = phone_check["status"]
                if phone_check.get("normalized"):
                    result["phone"] = phone_check["normalized"]

        result["field_provenance"] = provenance
        result["enrichment_conflicts"] = conflicts
        result["enrichment_provider_usage"] = usage
        result["enrichment_provider_calls"] = calls
        confidence_fields = {key: item for key, item in fields.items()}
        result["lead_score"] = max(int(result.get("lead_score") or 0),
                                   round(100 * sum(score_field(key, value)
                                                   for key, value in confidence_fields.items()) /
                                         max(1, len(confidence_fields))))
        return result

    def _quality(self, field: Optional[FieldValue]) -> float:
        if not field:
            return 0.0
        if field.verification_status == "invalid":
            return 0.0
        return score_field("", field)

    @staticmethod
    def _cache_key(lead: Dict[str, Any]) -> str:
        identity = {key: lead.get(key) for key in
                    ("linkedin_url", "full_name", "company_domain", "website")}
        serialized = json.dumps(identity, sort_keys=True, default=str).casefold()
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
