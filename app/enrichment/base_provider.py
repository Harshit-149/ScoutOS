"""Shared provider contracts and bounded HTTP behavior."""
from __future__ import annotations

import logging
import json
import random
import time
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass
class FieldValue:
    value: Any
    source: str
    confidence: float = 0.0
    verification_status: str = "unknown"
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class ProviderResult:
    fields: Dict[str, FieldValue] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


class ProviderError(Exception):
    """A sanitized provider failure safe to report without response bodies or secrets."""


class BaseProvider:
    name = "provider"
    endpoint = ""
    fields = frozenset()
    min_interval = 0.0

    def __init__(self, api_key: Optional[str], client: httpx.Client,
                 timeout: float = 15.0, max_retries: int = 2):
        self.api_key = (api_key or "").strip()
        self.client = client
        self.timeout = timeout
        self.max_retries = max_retries
        self.enabled = bool(self.api_key)
        self._last_request = 0.0
        self._rate_lock = threading.Lock()

    def supports(self, missing_fields: Iterable[str]) -> bool:
        return self.enabled and bool(self.fields.intersection(missing_fields))

    def search(self, lead: Dict[str, Any], missing_fields: Iterable[str]) -> ProviderResult:
        raise NotImplementedError

    def request_json(self, method: str, url: str, **kwargs: Any) -> Any:
        if not self.enabled:
            raise ProviderError("provider is disabled or not configured")
        kwargs.setdefault("timeout", self.timeout)
        max_response_bytes = 5 * 1024 * 1024
        for attempt in range(self.max_retries + 1):
            with self._rate_lock:
                wait = self.min_interval - (time.monotonic() - self._last_request)
                if wait > 0:
                    time.sleep(wait)
                self._last_request = time.monotonic()
            try:
                with self.client.stream(method, url, **kwargs) as response:
                    if response.status_code == 429 or 500 <= response.status_code < 600:
                        if attempt < self.max_retries:
                            delay = self._retry_delay(response, attempt)
                            logger.warning("%s transient HTTP %s; retry %d/%d",
                                           self.name, response.status_code, attempt + 1, self.max_retries)
                            time.sleep(delay)
                            continue
                    if response.status_code >= 400:
                        raise ProviderError(f"{self.name} returned HTTP {response.status_code}")
                    content_length = response.headers.get("content-length")
                    if content_length:
                        try:
                            if int(content_length) > max_response_bytes:
                                raise ProviderError(f"{self.name} returned an oversized response")
                        except ValueError:
                            pass
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > max_response_bytes:
                            raise ProviderError(f"{self.name} returned an oversized response")
                try:
                    return json.loads(body)
                except (ValueError, TypeError) as exc:
                    raise ProviderError(f"{self.name} returned malformed JSON") from exc
            except ProviderError:
                raise
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= self.max_retries:
                    raise ProviderError(f"{self.name} request failed ({type(exc).__name__})") from exc
                time.sleep(min(8.0, (2 ** attempt) + random.random()))
        raise ProviderError(f"{self.name} request failed")

    @staticmethod
    def _retry_delay(response: httpx.Response, attempt: int) -> float:
        value = response.headers.get("Retry-After")
        if value:
            try:
                return min(30.0, max(0.0, float(value)))
            except ValueError:
                try:
                    when = parsedate_to_datetime(value)
                    return min(30.0, max(0.0, (when - datetime.now(timezone.utc)).total_seconds()))
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(8.0, (2 ** attempt) + random.random())
