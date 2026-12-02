"""Thin wrapper around the Gemini API (google-genai SDK).

Every function has a fallback, so if the API is down, out of quota or not configured,
the agents keep working with templates instead of failing (graceful degradation).
"""
import json
import logging

from app import config

log = logging.getLogger("uvicorn.error")
_client = None


def get_client():
    """Create the Gemini client once (lazy) and reuse it."""
    global _client
    if _client is None:
        from google import genai
        _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


def generate_text(system: str, prompt: str, temperature: float = 0.4) -> str:
    from google.genai import types
    resp = get_client().models.generate_content(
        model=config.GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(system_instruction=system, temperature=temperature),
    )
    return (resp.text or "").strip()


def generate_json(system: str, prompt: str, schema: dict) -> dict:
    """Structured output: the model must answer with JSON matching `schema`."""
    from google.genai import types
    resp = get_client().models.generate_content(
        model=config.GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system, temperature=0,
            response_mime_type="application/json", response_json_schema=schema,
        ),
    )
    return json.loads(resp.text)


def compose_message(template: str, facts: dict, tone: str, channel: str) -> str:
    """Write an outbound patient message.

    Mock mode: fill the clinic-approved template.
    Gemini: personalise it in the clinic's tone, but keep every fact (times, links, numbers) exact.
    """
    filled = template.format(**facts)
    if config.MOCK_MODE:
        return filled
    try:
        return generate_text(
            system=(f"You write short {channel} messages for a clinic. Tone: {tone}. Max 60 words. "
                    "Keep every time, date, number, option and link exactly as given. No medical advice. "
                    "No emojis unless the channel is WhatsApp or Instagram. Return only the message."),
            prompt=f"Approved template (keep its meaning):\n{filled}\n\nFacts: {json.dumps(facts, default=str)}",
        ) or filled
    except Exception as exc:
        log.warning("LLM compose failed, using template: %s", str(exc)[:120])
        return filled
