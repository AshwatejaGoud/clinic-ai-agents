"""Tools for the conversational agents (Front Desk and Clinic Ops).

A tool = a Python function + a JSON schema. The LLM sees the schema, decides to call
the tool, our code runs it and sends the result back (function calling).

Security: clinic_id, patient and conversation come from the request context (ToolContext),
never from the LLM, so a prompt cannot touch another clinic's or patient's data.
"""
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from app import brain
from app.db import get_conn, now_iso


@dataclass
class ToolContext:
    clinic_id: str
    conversation_id: int | None = None
    patient_id: int | None = None
    lead_id: int | None = None
    contact_name: str = ""
    channel: str = "web"
    offered: list | None = None       # slots offered in this turn (saved with the reply for follow-ups)
    service: str | None = None        # service being discussed in this turn
    purpose: str | None = None        # why slots were offered: book | reschedule
    booking_id: int | None = None       # the booking being discussed (e.g. the one to move)
    booking_source: str = "front_desk"  # who filled the slot (front_desk | waitlist | speed_to_lead | recalls)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict              # JSON schema shown to the LLM
    fn: Callable[..., Any]        # fn(ctx, **args)


# ---------- Front Desk tools ----------

def ask_knowledge(ctx: ToolContext, question: str) -> dict:
    """Agent-to-agent call: Front Desk asks the Knowledge agent (RAG)."""
    from app.agents.knowledge import knowledge_agent
    return knowledge_agent.answer(ctx.clinic_id, question)


def find_open_slots(ctx: ToolContext, day: str | None = None, count: int = 2) -> dict:
    after = None
    if day:
        try:
            after = f"{date.fromisoformat(day).isoformat()}T00:00"
        except ValueError:
            return {"error": "day must be YYYY-MM-DD"}
    slots = brain.next_open_slots(ctx.clinic_id, n=min(count, 4), after=after, spread_days=not day)
    if day:
        slots = [s for s in slots if s["start_time"].startswith(day)] or slots
    ctx.offered = brain.offer(slots)
    return {"slots": [{"option": o["option"], "slot_id": o["slot_id"], "when": o["label"], "doctor": o["doctor"]}
                      for o in ctx.offered]}


def book_slot(ctx: ToolContext, slot_id: int, service: str, patient_name: str | None = None,
              phone: str | None = None) -> dict:
    patient_id = ctx.patient_id
    if not patient_id:
        if not (patient_name and phone):
            return {"error": "Need the patient's name and phone number to book."}
        patient_id = brain.create_patient(ctx.clinic_id, patient_name, phone, ctx.channel)
        _link_conversation_to_patient(ctx, patient_id)
    result = brain.book_slot(ctx.clinic_id, slot_id, patient_id, service, source=ctx.booking_source)
    if "booking_id" in result and ctx.lead_id:
        _mark_lead(ctx.lead_id, "booked")
    return result


def cancel_my_booking(ctx: ToolContext, booking_id: int | None = None) -> dict:
    if not ctx.patient_id:
        return {"error": "No booking found for this contact."}
    current = brain.upcoming_booking(ctx.clinic_id, ctx.patient_id)
    if not current or (booking_id and current["id"] != booking_id):
        return {"error": "No upcoming booking found."}
    booking = brain.set_booking_status(ctx.clinic_id, current["id"], "cancelled")
    # Linked workflow: a cancellation is an EVENT; the Gap Filler agent reacts to it.
    from app.events import publish
    publish("booking.cancelled", ctx.clinic_id, {"booking_id": current["id"], "slot_id": booking["slot_id"],
                                                 "service": booking["service"], "patient_id": ctx.patient_id})
    return {"cancelled_booking_id": current["id"], "when": brain.friendly_time(booking["start_time"])}


def get_my_booking(ctx: ToolContext, day: str | None = None, time: str | None = None) -> dict:
    if not ctx.patient_id:
        return {"booking": None}
    b = brain.upcoming_booking(ctx.clinic_id, ctx.patient_id, day, time)
    if b:
        ctx.booking_id = b["id"]
    return {"booking": {**b, "when": brain.friendly_time(b["start_time"])} if b else None}


def reschedule_booking(ctx: ToolContext, new_slot_id: int, booking_id: int | None = None) -> dict:
    """Move the patient's booking: book the new slot first, then free the old one (no gap in between)."""
    if not ctx.patient_id:
        return {"error": "No booking found for this contact."}
    booking_id = booking_id or ctx.booking_id
    current = None
    if booking_id:
        current = next((b for b in [brain.upcoming_booking(ctx.clinic_id, ctx.patient_id)] if b and b["id"] == booking_id), None)
        if current is None:
            conn = get_conn()
            row = conn.execute("SELECT b.id, b.service, b.slot_id, s.start_time FROM bookings b JOIN slots s ON s.id=b.slot_id "
                               "WHERE b.id=? AND b.patient_id=? AND b.status='confirmed'", (booking_id, ctx.patient_id)).fetchone()
            conn.close()
            current = dict(row) if row else None
    current = current or brain.upcoming_booking(ctx.clinic_id, ctx.patient_id)
    if not current:
        return {"error": "No upcoming booking to move."}
    new = brain.book_slot(ctx.clinic_id, new_slot_id, ctx.patient_id, current["service"], source="front_desk")
    if "error" in new:
        return new
    brain.set_booking_status(ctx.clinic_id, current["id"], "cancelled")
    from app.events import publish
    publish("booking.cancelled", ctx.clinic_id, {"booking_id": current["id"], "slot_id": current["slot_id"],
                                                 "service": current["service"], "patient_id": ctx.patient_id,
                                                 "reason": "rescheduled"})
    return {"new_booking": new, "old_slot": brain.friendly_time(current["start_time"]), "old_slot_to_waitlist": True}


def join_waitlist(ctx: ToolContext, service: str) -> dict:
    if not ctx.patient_id:
        return {"error": "Need to book or register first."}
    conn = get_conn()
    with conn:
        wid = conn.execute("INSERT INTO waitlist (clinic_id, patient_id, service, created_at) VALUES (?,?,?,?)",
                           (ctx.clinic_id, ctx.patient_id, service, now_iso())).lastrowid
    conn.close()
    return {"waitlist_id": wid, "note": "We'll message you as soon as an earlier slot opens."}


def handoff_to_staff(ctx: ToolContext, reason: str) -> dict:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE conversations SET handled_by='staff' WHERE id=?", (ctx.conversation_id,))
    conn.close()
    brain.create_task(ctx.clinic_id, f"Reply to {ctx.contact_name}: {reason}", "front office", "front_desk", "high")
    return {"handed_off": True}


def _link_conversation_to_patient(ctx: ToolContext, patient_id: int) -> None:
    ctx.patient_id = patient_id
    conn = get_conn()
    with conn:
        conn.execute("UPDATE conversations SET patient_id=? WHERE id=?", (patient_id, ctx.conversation_id))
    conn.close()


def _mark_lead(lead_id: int, status: str) -> None:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE leads SET status=?, booked_at=? WHERE id=?", (status, now_iso(), lead_id))
    conn.close()
    brain.trace("lead", lead_id=lead_id, status=status)


# ---------- Clinic Ops tools (staff-facing) ----------

# Each "view" becomes a table in a sandbox that contains ONLY this clinic's rows.
INSIGHT_VIEWS = {
    "my_bookings": "SELECT b.id, p.name AS patient, b.service, b.status, b.source, s.start_time, d.name AS doctor "
                   "FROM bookings b JOIN slots s ON s.id=b.slot_id JOIN doctors d ON d.id=s.doctor_id "
                   "JOIN patients p ON p.id=b.patient_id WHERE b.clinic_id = ?",
    "my_slots": "SELECT s.id, s.start_time, s.is_booked, d.name AS doctor FROM slots s "
                "JOIN doctors d ON d.id=s.doctor_id WHERE s.clinic_id = ?",
    "my_patients": "SELECT id, name, preferred_channel, last_visit, recall_due, opted_out FROM patients WHERE clinic_id = ?",
    "my_leads": "SELECT id, name, source, interest, status, created_at FROM leads WHERE clinic_id = ?",
    "my_feedback": "SELECT f.id, p.name AS patient, f.rating, f.comment, f.routed_to, f.created_at FROM feedback f "
                   "JOIN patients p ON p.id=f.patient_id WHERE f.clinic_id = ?",
    "my_tasks": "SELECT id, title, assignee, priority, status, created_by FROM tasks WHERE clinic_id = ?",
    "my_claims": "SELECT c.id, p.name AS patient, c.insurer, c.service, c.amount, c.status, c.created_at FROM claims c "
                 "JOIN patients p ON p.id=c.patient_id WHERE c.clinic_id = ?",
    "my_services": "SELECT name, price, minutes, insurance_covered FROM services WHERE clinic_id = ?",
}
INSIGHT_SCHEMA_TEXT = """Tables (already filtered to this clinic), SQLite dialect:
- my_bookings(id, patient, service, status ['confirmed','cancelled','completed','no_show'], source, start_time 'YYYY-MM-DDTHH:MM', doctor)
- my_slots(id, start_time, is_booked 0/1, doctor)
- my_patients(id, name, preferred_channel, last_visit, recall_due, opted_out)
- my_leads(id, name, source, interest, status ['new','contacted','booked'], created_at)
- my_feedback(id, patient, rating 1-5, comment, routed_to, created_at)
- my_tasks(id, title, assignee, priority, status, created_by)
- my_claims(id, patient, insurer, service, amount, status, created_at)
- my_services(name, price, minutes, insurance_covered)
Use date(start_time) for dates. Today is {today}."""


def run_readonly_sql(ctx: ToolContext, query: str) -> dict:
    """Text-to-SQL with guardrails: SELECT only, per-clinic sandbox, authorizer blocks writes, max 50 rows."""
    q = query.strip().rstrip(";")
    if not q.lower().startswith(("select", "with")):
        return {"error": "Only SELECT queries are allowed."}
    src, sandbox = get_conn(), sqlite3.connect(":memory:")
    try:
        for name, sql in INSIGHT_VIEWS.items():
            cur = src.execute(sql, (ctx.clinic_id,))
            cols = [c[0] for c in cur.description]
            sandbox.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
            sandbox.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(cols))})", cur.fetchall())

        def authorizer(action, *_):
            ok = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION)
            return sqlite3.SQLITE_OK if action in ok else sqlite3.SQLITE_DENY

        sandbox.set_authorizer(authorizer)
        cur = sandbox.execute(q)
        cols = [c[0] for c in cur.description]
        return {"columns": cols, "rows": [dict(zip(cols, r)) for r in cur.fetchmany(50)]}
    except sqlite3.Error as e:
        return {"error": f"SQL error: {e}"}
    finally:
        src.close()
        sandbox.close()


def create_team_task(ctx: ToolContext, title: str, assignee: str = "front office", priority: str = "normal") -> dict:
    return {"task_id": brain.create_task(ctx.clinic_id, title, assignee, "clinic_ops", priority)}


# ---------- Registry ----------

def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("ask_knowledge", "Ask the Knowledge agent about services, prices, timings, policies, aftercare or location.",
         _schema({"question": {"type": "string"}}, ["question"]), ask_knowledge),
    Tool("find_open_slots", "Get the next free appointment slots, optionally from a given day.",
         _schema({"day": {"type": "string", "description": "YYYY-MM-DD"}, "count": {"type": "integer"}}),
         find_open_slots),
    Tool("book_slot", "Book a slot. For a new contact, patient_name and phone are required. Only after the patient confirms.",
         _schema({"slot_id": {"type": "integer"}, "service": {"type": "string"},
                  "patient_name": {"type": "string"}, "phone": {"type": "string"}}, ["slot_id", "service"]),
         book_slot),
    Tool("get_my_booking", "Look up this patient's upcoming booking (optionally the one on a day/time they mention).",
         _schema({"day": {"type": "string", "description": "YYYY-MM-DD"}, "time": {"type": "string", "description": "HH:MM 24h"}}),
         get_my_booking),
    Tool("reschedule_booking", "Move a booking to a new slot (offer slots first, then use the chosen slot_id).",
         _schema({"new_slot_id": {"type": "integer"}, "booking_id": {"type": "integer"}}, ["new_slot_id"]), reschedule_booking),
    Tool("cancel_my_booking", "Cancel this patient's upcoming booking.",
         _schema({"booking_id": {"type": "integer"}}), cancel_my_booking),
    Tool("join_waitlist", "Add this patient to the waitlist for an earlier slot.",
         _schema({"service": {"type": "string"}}, ["service"]), join_waitlist),
    Tool("handoff_to_staff", "Hand the conversation to a human (complaints, medical questions, anything unsure).",
         _schema({"reason": {"type": "string"}}, ["reason"]), handoff_to_staff),
    Tool("run_readonly_sql", "Run one read-only SQL SELECT on the clinic's data.",
         _schema({"query": {"type": "string"}}, ["query"]), run_readonly_sql),
    Tool("create_team_task", "Create a task for the clinic team.",
         _schema({"title": {"type": "string"}, "assignee": {"type": "string"},
                  "priority": {"type": "string", "enum": ["low", "normal", "high"]}}, ["title"]),
         create_team_task),
]}


def call_tool(name: str, ctx: ToolContext, args: dict) -> Any:
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool {name}"}
    try:
        return tool.fn(ctx, **args)
    except TypeError as e:            # the LLM sent wrong or missing arguments
        return {"error": f"Bad arguments: {e}"}
