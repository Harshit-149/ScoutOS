"""Configurable confidence scoring for field candidates."""
from __future__ import annotations

from typing import Any, Dict

PROVIDER_RELIABILITY = {
    "native": 0.78, "bio": 0.92, "website": 0.82, "contact_page": 0.82,
    "bio_link": 0.78, "pattern": 0.65, "smtp_guess": 0.70, "hunter.io": 0.84,
    "apollo": 0.82, "hunter": 0.84, "signalhire": 0.82, "contactout": 0.82,
}


def score_field(field_name: str, candidate: Any, existing: Any = None,
                agreement_count: int = 0) -> float:
    confidence = float(getattr(candidate, "confidence", 0.0) or 0.0)
    source = getattr(candidate, "source", "unknown")
    base = PROVIDER_RELIABILITY.get(source, 0.55)
    score = min(base, min(1.0, confidence)) if confidence > 0 else base
    status = getattr(candidate, "verification_status", "unknown")
    if status == "verified":
        score += 0.12
    elif status == "risky":
        score -= 0.20
    elif status == "invalid":
        score -= 0.50
    if agreement_count:
        score += min(0.10, agreement_count * 0.05)
    if existing and str(getattr(existing, "value", existing)).casefold() == str(candidate.value).casefold():
        score += 0.10
    return round(max(0.0, min(1.0, score)), 3)


def summarize_confidence(fields: Dict[str, Any]) -> int:
    values = [score_field(key, value) for key, value in fields.items()]
    return round(100 * (sum(values) / len(values))) if values else 0
