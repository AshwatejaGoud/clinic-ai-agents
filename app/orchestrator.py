"""Orchestrator: the entry points into the AI team.

    inbound message (any channel) -> guardrails -> opt-out / staff-takeover checks
        -> a rating reply?  -> publish feedback.received (Reviews agent)
        -> otherwise        -> Front Desk agent (which may call the Knowledge agent)
    staff question       -> Clinic Ops agent
    business event       -> event bus -> subscribed agents (Speed-to-lead, Gap filler, Reviews, Claims ...)

Every call returns its result plus a full trace, and every step is streamed live to the dashboard.
"""
import random
import re
import time
from datetime import date, timedelta

from app import brain, nlp, realtime
from app.agents.clinic_ops import clinic_ops_agent
from app.agents.front_desk import front_desk_agent
from app.db import SERVICES, get_conn, now_iso
from app.events import publish
from app.guardrails import check_input
from app.tools import ToolContext


def traced(clinic_id: str, fn, *args, **kwargs) -> dict:
    """Run fn with a fresh trace (returned) and live streaming (SSE) for this clinic."""
    t_token = brain.current_trace.set([])
    c_token = realtime.current_clinic.set(clinic_id)
    start = time.perf_counter()
    try:
        result = fn(*args, **kwargs)
        return {"result": result, "trace": brain.current_trace.get(),
                "latency_ms": round((time.perf_counter() - start) * 1000)}
    finally:
        brain.current_trace.reset(t_token)
        realtime.current_clinic.reset(c_token)


# ---------- Inbound patient messages (One Inbox) ----------

def handle_inbound(clinic_id: str, text: str, conversation_id: int | None = None,
                   contact_name: str = "Website visitor", channel: str = "web") -> dict:
    clinic = brain.get_clinic(clinic_id)
    if conversation_id is None:
        conversation_id = brain.get_or_create_conversation(clinic_id, contact_name, channel)
    conv = brain.get_conversation(conversation_id)
    if not conv or conv["clinic_id"] != clinic_id:
        return {"error": "conversation not found"}
    msg_id = brain.add_inbound(conversation_id, text)
    brain.trace("inbound", channel=conv["channel"], contact=conv["contact_name"], text=text,
                conversation_id=conversation_id, message_id=msg_id)

    allowed, canned, reason = check_input(text)
    if not allowed:
        brain.trace("guardrail", reason=reason, conversation_id=conversation_id)
        if reason == "emergency":
            brain.create_task(clinic_id, f"URGENT: possible emergency from {conv['contact_name']}: {text[:80]}",
                              clinic["owner_name"], "guardrails", "high")
        brain.send_message(clinic_id, conversation_id, "front_desk", canned, force_send=True)
        return {"conversation_id": conversation_id, "reply": canned, "handled_by": "guardrails"}

    if text.strip().upper() in ("STOP", "UNSUBSCRIBE") and conv["patient_id"]:
        brain.set_opt_out(conv["patient_id"], True)
        reply = "You're unsubscribed and won't get reminders from us. Reply START to opt back in."
        brain.send_message(clinic_id, conversation_id, "front_desk", reply, force_send=True)
        return {"conversation_id": conversation_id, "reply": reply, "handled_by": "opt_out"}
    if text.strip().upper() == "START" and conv["patient_id"]:
        brain.set_opt_out(conv["patient_id"], False)

    if conv["handled_by"] == "staff":
        brain.trace("skipped", agent="front_desk", reason="staff has taken over - AI stays quiet",
                    conversation_id=conversation_id)
        return {"conversation_id": conversation_id, "reply": None, "handled_by": "staff"}

    history = brain.conversation_history(conversation_id)
    last_ai = next((m for m in reversed(history[:-1]) if m["role"] != "patient"), None)
    if last_ai and last_ai.get("meta", {}).get("awaiting") == "rating" and conv["patient_id"]:
        rating, comment, mood = _read_feedback(text)
        if rating:
            brain.trace("nlp", agent="reviews", conversation_id=conversation_id, intent="feedback",
                        confidence=1.0, entities={"rating": rating}, sentiment=round(mood, 2))
            publish("feedback.received", clinic_id, {
                "patient_id": conv["patient_id"], "rating": rating, "comment": comment, "sentiment": mood,
                "booking_id": last_ai["meta"].get("booking_id")})
            return {"conversation_id": conversation_id, "handled_by": "reviews"}

    ctx = ToolContext(clinic_id=clinic_id, conversation_id=conversation_id, patient_id=conv["patient_id"],
                      lead_id=conv["lead_id"], contact_name=conv["contact_name"], channel=conv["channel"])
    reply = front_desk_agent.run(text, ctx, clinic, history[:-1])
    meta = {"offered": ctx.offered, "service": ctx.service, "purpose": ctx.purpose,
            "booking_id": ctx.booking_id} if ctx.offered else None
    brain.send_message(clinic_id, conversation_id, "front_desk", reply, meta=meta, force_send=True)
    return {"conversation_id": conversation_id, "reply": reply, "handled_by": "front_desk"}


def _read_feedback(text: str) -> tuple[int | None, str | None, float]:
    """'2 - waited 40 minutes' -> (2, 'waited 40 minutes', -1.0). No number? Use sentiment (NLP)."""
    mood = nlp.sentiment(text)
    m = re.match(r"^\s*([1-5])(?:\s*(?:/\s*5|stars?|out of 5))?[\s,.:!-]*(.*)$", text, re.S)
    if m:
        return int(m.group(1)), (m.group(2).strip() or None), mood
    if abs(mood) >= 0.5:
        return (5 if mood > 0 else 2), text.strip(), mood
    return None, None, mood


# ---------- Staff assistant ----------

def staff_ask(clinic_id: str, question: str) -> dict:
    clinic = brain.get_clinic(clinic_id)
    ctx = ToolContext(clinic_id=clinic_id, contact_name="staff")
    return {"answer": clinic_ops_agent.run(question, ctx, clinic, [])}


# ---------- Speed-to-lead: a lead form from an ad ----------

def create_lead(clinic_id: str, name: str, phone: str, interest: str, source: str, channel: str) -> dict:
    conn = get_conn()
    with conn:
        lead_id = conn.execute(
            "INSERT INTO leads (clinic_id, name, phone, source, interest, created_at) VALUES (?,?,?,?,?,?)",
            (clinic_id, name, phone, source, interest, now_iso())).lastrowid
    conn.close()
    brain.trace("lead", lead_id=lead_id, status="new", source=source, name=name, interest=interest)
    results = publish("lead.created", clinic_id, {"lead_id": lead_id, "name": name, "source": source,
                                                  "interest": interest, "channel": channel})
    first = results[0]["result"] if results and "result" in results[0] else {}
    return {"lead_id": lead_id, "conversation_id": first.get("conversation_id"),
            "response_ms": first.get("response_ms"), "events": results}


# ---------- "Real moments" scenarios ----------

def scenario(clinic_id: str, kind: str) -> dict:
    if kind == "cancel":
        return _scenario_cancel(clinic_id)
    if kind == "checkup":
        return _scenario_checkup(clinic_id)
    if kind == "bad_visit":
        return _scenario_bad_visit(clinic_id)
    return {"error": f"unknown scenario {kind}"}


def _scenario_cancel(clinic_id: str) -> dict:
    conn = get_conn()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    row = conn.execute(
        "SELECT b.id, b.patient_id, s.start_time, p.name FROM bookings b JOIN slots s ON s.id=b.slot_id "
        "JOIN patients p ON p.id=b.patient_id WHERE b.clinic_id=? AND b.status='confirmed' AND s.start_time > ? "
        "AND p.opted_out=0 AND p.id NOT IN (SELECT patient_id FROM waitlist WHERE clinic_id=?) "
        "ORDER BY (s.start_time LIKE ?) DESC, (substr(s.start_time,12,5)='14:30') DESC, s.start_time LIMIT 1",
        (clinic_id, now_iso(), clinic_id, f"{tomorrow}%")).fetchone()
    if conn.execute("SELECT COUNT(*) FROM waitlist WHERE clinic_id=? AND status='waiting'", (clinic_id,)).fetchone()[0] == 0:
        with conn:
            conn.execute("UPDATE waitlist SET status='waiting' WHERE clinic_id=?", (clinic_id,))
    waiting = conn.execute(
        "SELECT p.id, p.name FROM waitlist w JOIN patients p ON p.id=w.patient_id WHERE w.clinic_id=? "
        "AND w.status='waiting' ORDER BY w.created_at, w.id LIMIT 1", (clinic_id,)).fetchone()
    conn.close()
    if not row:
        return {"error": "No upcoming bookings left - press Reset demo data."}
    p_conv = brain.get_or_create_conversation(clinic_id, row["name"], "whatsapp", patient_id=row["patient_id"])
    w_conv = brain.get_or_create_conversation(clinic_id, waiting["name"], "whatsapp", patient_id=waiting["id"]) \
        if waiting else None
    when = nlp.friendly_time(row["start_time"])
    return {"patient_conversation": p_conv, "patient": row["name"], "waitlist_conversation": w_conv,
            "waitlist_patient": waiting["name"] if waiting else None, "slot_id_hint": row["start_time"],
            "opening_message": f"Sorry, I can't make my {when.split(' ', 1)[1]} {when.split(' ')[0]}.",
            "suggested_replies": ["2", "Yes please", "Cancel my appointment"]}


def _scenario_checkup(clinic_id: str) -> dict:
    conn = get_conn()
    p = conn.execute(
        "SELECT id, name FROM patients p WHERE clinic_id=? AND opted_out=0 AND recall_due <= ? "
        "AND NOT EXISTS (SELECT 1 FROM bookings b WHERE b.patient_id=p.id AND b.status='confirmed') "
        "AND NOT EXISTS (SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id "
        "  WHERE c.patient_id=p.id AND m.sender='recalls') ORDER BY recall_due LIMIT 1",
        (clinic_id, (date.today() + timedelta(days=7)).isoformat())).fetchone()
    if not p:
        conn.close()
        return {"error": "No more patients due for a check-up - press Reset demo data."}
    with conn:
        conn.execute("UPDATE patients SET preferred_channel='whatsapp' WHERE id=?", (p["id"],))
    conn.close()
    events = publish("schedule.recalls", clinic_id, {"patient_id": p["id"], "limit": 1})
    res = events[0]["result"]["results"][0] if events and events[0].get("result", {}).get("results") else {}
    return {"patient_conversation": res.get("conversation_id"), "patient": p["name"],
            "message_id": res.get("message_id"), "status": res.get("status"),
            "suggested_replies": ["1", "Friday works", "Put me on the waitlist"]}


def _scenario_bad_visit(clinic_id: str) -> dict:
    conn = get_conn()
    row = conn.execute(
        "SELECT b.id, b.patient_id, b.service, b.slot_id, p.name FROM bookings b JOIN slots s ON s.id=b.slot_id "
        "JOIN patients p ON p.id=b.patient_id WHERE b.clinic_id=? AND b.status='confirmed' AND p.opted_out=0 "
        "ORDER BY (date(s.start_time)=date('now','localtime')) DESC, s.start_time LIMIT 1", (clinic_id,)).fetchone()
    conn.close()
    if not row:
        return {"error": "No bookings left - press Reset demo data."}
    p_conv = brain.get_or_create_conversation(clinic_id, row["name"], "whatsapp", patient_id=row["patient_id"])
    clinic = brain.get_clinic(clinic_id)
    owner_conv = brain.owner_conversation(clinic_id)
    brain.set_booking_status(clinic_id, row["id"], "completed")
    publish("visit.completed", clinic_id, {"booking_id": row["id"], "patient_id": row["patient_id"],
                                           "slot_id": row["slot_id"], "service": row["service"]})
    return {"patient_conversation": p_conv, "patient": row["name"], "owner_conversation": owner_conv,
            "owner": clinic["owner_name"],
            "suggested_replies": ["2 - waited 40 minutes past my appointment time", "5 - loved it, so gentle!"]}


# ---------- Simulated business events ----------

LEAD_NAMES = ["Aditi Verma", "Rahul Nair", "Sana Mirza", "Vikram Rao", "Nisha Bhat", "Karthik S", "Zara Sheikh",
              "Leo Grant", "Ananya Iyer", "Rohit Das"]


def _pick_booking(clinic_id: str, future_only: bool) -> dict | None:
    conn = get_conn()
    sql = ("SELECT b.id, b.patient_id, b.service, b.slot_id, s.start_time FROM bookings b JOIN slots s ON s.id=b.slot_id "
           "WHERE b.clinic_id=? AND b.status='confirmed'")
    params: list = [clinic_id]
    if future_only:
        sql += " AND s.start_time > ?"
        params.append(now_iso())
    row = conn.execute(sql + " ORDER BY s.start_time LIMIT 1", params).fetchone()
    conn.close()
    return dict(row) if row else None


def simulate(clinic_id: str, kind: str) -> dict:
    if kind == "new_lead":
        return create_lead(clinic_id, random.choice(LEAD_NAMES), f"9{random.randint(100000000, 999999999)}",
                           random.choice(SERVICES[clinic_id]), "instagram_ad", "whatsapp")
    if kind in ("cancel", "no_show", "complete_visit"):
        booking = _pick_booking(clinic_id, future_only=(kind == "cancel"))
        if not booking:
            return {"error": "No confirmed bookings left - press Reset demo data."}
        status = {"cancel": "cancelled", "no_show": "no_show", "complete_visit": "completed"}[kind]
        brain.set_booking_status(clinic_id, booking["id"], status)
        event = {"cancel": "booking.cancelled", "no_show": "booking.no_show", "complete_visit": "visit.completed"}[kind]
        return {"booking_id": booking["id"], "events": publish(event, clinic_id, {
            "booking_id": booking["id"], "patient_id": booking["patient_id"], "slot_id": booking["slot_id"],
            "service": booking["service"]})}
    if kind == "morning_brief":
        return {"events": publish("schedule.morning", clinic_id, {})}
    if kind == "recalls":
        return {"events": publish("schedule.recalls", clinic_id, {})}
    return {"error": f"unknown simulation {kind}"}


def run_day(clinic_id: str) -> list[dict]:
    """The 'day with ASVIAN agents' timeline, run end to end with real data."""
    steps = []

    def step(time_label: str, key: str, title: str, fn, *args):
        out = traced(clinic_id, fn, *args)
        steps.append({"time": time_label, "key": key, "title": title, **out})
        return out["result"]

    step("7:00", "brief", "Morning brief", simulate, clinic_id, "morning_brief")
    step("9:02", "recall", "Recall", scenario, clinic_id, "checkup")
    step("11:40", "cancel", "Cancellation refilled", simulate, clinic_id, "cancel")
    bad = step("14:15", "review", "Review asked", scenario, clinic_id, "bad_visit")
    if bad and bad.get("patient_conversation"):
        step("18:30", "owner", "Feedback to the owner", handle_inbound, clinic_id,
             "2 - waited 40 minutes past my appointment time", bad["patient_conversation"])
    step("21:04", "after_hours", "After-hours enquiry", handle_inbound, clinic_id,
         "Hi, I've got a toothache. Is anyone there?", None, random.choice(LEAD_NAMES), "web")
    return steps
