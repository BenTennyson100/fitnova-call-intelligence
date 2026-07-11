"""PII redaction. Runs on every utterance BEFORE it is stored or sent to the
LLM, so raw PII never lands in the database or the model context. Regex-based
and conservative — tuned for Indian phone numbers, emails, card and PAN.

Trade-off (worth stating in the writeup): regex is fast, deterministic and
offline, but misses spelled-out or obfuscated PII. A production system would
add an NER pass (e.g. spaCy / Presidio) for names and addresses.
"""
from __future__ import annotations
import re

PATTERNS = {
    "[CARD]":  re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "[PHONE]": re.compile(r"(?:\+?91[\s-]?)?\b\d{5}[\s-]?\d{5}\b|\b\d{10}\b"),
    "[EMAIL]": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "[PAN]":   re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
}
# Order matters: card (longest digit runs) before phone.
_ORDER = ["[EMAIL]", "[PAN]", "[CARD]", "[PHONE]"]


def redact(text: str) -> str:
    for token in _ORDER:
        text = PATTERNS[token].sub(token, text)
    return text


def redact_phone(phone: str | None) -> str | None:
    """Hash-free customer reference: keep last 2 digits for support, mask rest."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    return f"XXXXXX{digits[-2:]}" if len(digits) >= 2 else "[REDACTED]"
