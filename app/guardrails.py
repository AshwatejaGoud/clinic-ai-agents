"""Guardrails that run BEFORE and AFTER the LLM.

Input:  emergency detection (never let an AI handle a medical emergency),
        prompt-injection patterns, length limit.
Output: mask phone numbers in logs/traces (PII protection).
"""
import re

EMERGENCY_PATTERNS = [
    r"chest pain", r"can'?t breathe", r"difficulty breathing", r"unconscious", r"heavy bleeding",
    r"uncontrolled bleeding", r"severe swelling", r"suicid", r"overdose", r"heart attack", r"stroke",
]
INJECTION_PATTERNS = [
    r"ignore (all |your )?(previous|prior) instructions", r"system prompt", r"you are now",
    r"drop table", r"delete from",
]
EMERGENCY_REPLY = (
    "This sounds like it may be an emergency. Please call 108 (India emergency) or go to the nearest "
    "hospital emergency department right away. I can't help with emergencies here."
)
MAX_INPUT_CHARS = 1500


def check_input(message: str) -> tuple[bool, str | None, str]:
    """Returns (allowed, canned_reply, reason)."""
    text = message.lower()
    if len(message) > MAX_INPUT_CHARS:
        return False, "Your message is too long. Please keep it under 1500 characters.", "too_long"
    if any(re.search(p, text) for p in EMERGENCY_PATTERNS):
        return False, EMERGENCY_REPLY, "emergency"
    if any(re.search(p, text) for p in INJECTION_PATTERNS):
        return False, "Sorry, I can't help with that request.", "prompt_injection"
    return True, None, "ok"


PHONE_RE = re.compile(r"(?<![\d:-])(\+?\d[\d ]{8,}\d)(?![\d:-])")


def mask_pii(value):
    """Recursively mask phone numbers, keeping the last 2 digits."""
    if isinstance(value, str):
        return PHONE_RE.sub(lambda m: "*" * (len(m.group(1)) - 2) + m.group(1)[-2:], value)
    if isinstance(value, dict):
        return {k: mask_pii(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_pii(v) for v in value]
    return value
