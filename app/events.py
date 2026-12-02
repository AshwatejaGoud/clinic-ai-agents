"""Event bus: how agents work together without calling each other directly.

Something happens (a booking is cancelled, a new ad lead arrives, a visit is completed)
-> an event is PUBLISHED -> every agent SUBSCRIBED to that event type reacts.

    booking.cancelled  -> Gap Filler offers the slot to the waitlist
    booking.no_show    -> Gap Filler sends a rebook message
    lead.created       -> Speed-to-lead replies in seconds with open slots
    visit.completed    -> Reviews asks for feedback, Treatment schedules the next step
    feedback.received  -> Reviews routes happy -> public review, unhappy -> owner privately
    schedule.morning   -> Morning Brief (in production: Cloud Scheduler at 7:00)
    schedule.recalls   -> Recalls finds patients due for a check-up

In production this would be Google Pub/Sub or Cloud Tasks (async, retries, dead-letter queue).
Here it runs synchronously so the whole chain is visible in one trace.
"""
import json
from collections import defaultdict
from typing import Callable

from app.brain import get_setting, trace
from app.db import get_conn, now_iso

_subscribers: dict[str, list[tuple[str, Callable]]] = defaultdict(list)
MAX_DEPTH = 3          # stops event loops (A triggers B triggers A ...)
_depth = 0


def subscribe(event_type: str, agent_name: str, handler: Callable) -> None:
    _subscribers[event_type].append((agent_name, handler))


def subscriptions() -> dict[str, list[str]]:
    return {etype: [name for name, _ in subs] for etype, subs in _subscribers.items()}


def publish(event_type: str, clinic_id: str, payload: dict) -> list[dict]:
    global _depth
    handlers = _subscribers.get(event_type, [])
    trace("event", type=event_type, payload=payload, subscribers=[n for n, _ in handlers])
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO events (clinic_id, type, payload, handled_by, created_at) VALUES (?,?,?,?,?)",
                     (clinic_id, event_type, json.dumps(payload), ",".join(n for n, _ in handlers), now_iso()))
    conn.close()

    if _depth >= MAX_DEPTH:
        trace("blocked", reason="max event depth reached", type=event_type)
        return []
    results = []
    _depth += 1
    try:
        for agent_name, handler in handlers:
            if not get_setting(clinic_id, agent_name).get("enabled"):
                trace("skipped", agent=agent_name, reason="agent switched off by clinic")
                continue
            try:
                results.append({"agent": agent_name, "result": handler(clinic_id, payload)})
            except Exception as exc:              # one failing agent must not break the others
                trace("error", agent=agent_name, error=str(exc)[:200])
                results.append({"agent": agent_name, "error": str(exc)[:200]})
    finally:
        _depth -= 1
    return results
