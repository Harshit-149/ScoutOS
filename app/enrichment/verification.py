"""Email and phone checks kept separate from provider retrieval."""
from __future__ import annotations

import ipaddress
import logging
import re
import smtplib
import socket
from typing import Any, Dict, Optional

import dns.resolver

from .result_normalizer import EMAIL_RE

logger = logging.getLogger(__name__)


class VerificationEngine:
    def __init__(self, smtp_enabled: bool = True, smtp_timeout: float = 5.0):
        self.smtp_enabled = smtp_enabled
        self.smtp_timeout = smtp_timeout

    def verify_email(self, email: str) -> Dict[str, Any]:
        if not isinstance(email, str) or not EMAIL_RE.fullmatch(email.strip()):
            return {"status": "invalid", "reason": "format"}
        domain = email.rsplit("@", 1)[1].lower()
        resolver = dns.resolver.Resolver()
        resolver.lifetime = 3.0
        try:
            mx_records = resolver.resolve(domain, "MX")
            mx_host = str(sorted(mx_records, key=lambda item: item.preference)[0].exchange).rstrip(".")
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers,
                dns.exception.Timeout, OSError):
            return {"status": "risky", "reason": "no_mx"}
        if not self.smtp_enabled:
            return {"status": "unverified", "reason": "smtp_disabled"}
        try:
            with smtplib.SMTP(timeout=self.smtp_timeout) as smtp:
                smtp.connect(mx_host, 25)
                smtp.helo("scoutos.local")
                smtp.mail("verify@scoutos.local")
                code, _ = smtp.rcpt(email)
                if code != 250:
                    return {"status": "unverified", "reason": "recipient_not_confirmed"}
                fake = f"scoutos-nonexistent-{socket.gethostname().replace('.', '-')}-q7x9@{domain}"
                fake_code, _ = smtp.rcpt(fake)
                if fake_code == 250:
                    return {"status": "risky", "reason": "catch_all"}
                return {"status": "verified", "reason": "smtp_accept"}
        except (smtplib.SMTPException, socket.timeout, OSError) as exc:
            logger.info("SMTP verification unavailable (%s)", type(exc).__name__)
            return {"status": "unknown", "reason": "smtp_unavailable"}

    @staticmethod
    def verify_phone(phone: str) -> Dict[str, Any]:
        if not isinstance(phone, str):
            return {"status": "invalid", "normalized": None}
        digits = re.sub(r"\D", "", phone)
        if not 7 <= len(digits) <= 15:
            return {"status": "invalid", "normalized": None}
        normalized = ("+" + digits) if phone.strip().startswith("+") else digits
        return {"status": "unverified", "normalized": normalized}
