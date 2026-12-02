"""The Clinic Brain: the shared hub every agent connects to.

It holds the clinic's profile (services, tone, owner, follow-up rules), its knowledge
base (RAG), the calendar, and the One Inbox. Agents never talk to the database directly:
they go through these functions, so rules like opt-out, staff takeover and approvals
are enforced in ONE place for every agent.
"""
import json
from contextvars import ContextVar
from datetime import datetime

from app.db import DEFAULT_TEMPLATES, get_conn, now_iso
from app import realtime
from app.guardrails import mask_pii
from app.nlp import friendly_time
from app.rag import knowledge_base

# ---------- Activity trace (observability) ----------
# Every event, agent step, tool call and message is (1) added to the request's trace and
# (2) pushed live to the dashboard over Server-Sent Events.
current_trace: ContextVar[list | None] = ContextVar("current_trace", default=None)


def trace(kind: str, clinic_id: str | None = None, **data) -> None:
    item = {"kind": kind, "at": datetime.now().strftime("%H:%M:%S"), **mask_pii(data)}
    items = current_trace.get()
    if items is not None:
        items.append(item)
    cid = clinic_id or realtime.current_clinic.get()
    if cid:
        realtime.broadcast({"clinic_id": cid, **item})


# ---------- Clinic profile & settings ----------

def get_clinic(clinic_id: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM clinics WHERE id=?", (clinic_id,)).fetchone()
    conn.close()
    if not row:
        return None
    clinic = dict(row)
    clinic["followup_rules"] = json.loads(clinic["followup_rules"])
    return clinic


def list_clinics() -> list[dict]:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute("SELECT id, name, specialty, city FROM clinics")]
    conn.close()
    return rows


def get_setting(clinic_id: str, agent: str) -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM agent_settings WHERE clinic_id=? AND agent=?", (clinic_id, agent)).fetchone()
    conn.close()
    return dict(row) if row else {"enabled": 1, "require_approval": 0, "template": None}


def template(clinic_id: str, key: str) -> str:
    """Clinic-edited wording if set, otherwise the default template."""
    custom = get_setting(clinic_id, key).get("template")
    return custom or DEFAULT_TEMPLATES[key]


# ---------- Knowledge (RAG) ----------

def search_knowledge(clinic_id: str, query: str) -> list[dict]:
    return knowledge_base.retrieve(query, clinic_id)


# ---------- Calendar ----------

def next_open_slots(clinic_id: str, n: int = 2, after: str | None = None, spread_days: bool = True) -> list[dict]:
    """Next free future slots. With spread_days, options land on different days (e.g. 'Thu 9:30 or Fri 4:10')."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT s.id AS slot_id, s.start_time, d.name AS doctor FROM slots s JOIN doctors d ON d.id=s.doctor_id "
        "WHERE s.clinic_id=? AND s.is_booked=0 AND s.start_time > ? ORDER BY s.start_time LIMIT 200",
        (clinic_id, after or now_iso())).fetchall()
    conn.close()
    picked: list[dict] = []
    for r in rows:
        day, hm = r["start_time"][:10], r["start_time"][11:16]
        if any(p["start_time"] == r["start_time"] for p in picked):
            continue
        if spread_days and any(p["start_time"][:10] == day for p in picked):
            continue
        if picked and any(p["start_time"][11:16] == hm for p in picked):     # vary the time of day too
            continue
        picked.append(dict(r))
        if len(picked) == n:
            break
    if len(picked) < n:                                    # not enough distinct days -> fill in order
        for r in rows:
            if all(p["slot_id"] != r["slot_id"] and p["start_time"] != r["start_time"] for p in picked):
                picked.append(dict(r))
            if len(picked) == n:
                break
    return picked


def slot_label(start_time: str) -> str:
    return datetime.fromisoformat(start_time).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def format_slots(slots: list[dict]) -> str:
    """Natural wording: 'tomorrow 9:30am or Friday 4:10pm'."""
    labels = [friendly_time(s["start_time"]) for s in slots]
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " or " + labels[-1]


def offer(slots: list[dict]) -> list[dict]:
    """Options saved with a message so a later reply ('2', 'Friday 4:10') can be matched."""
    return [{"option": i, "slot_id": s["slot_id"], "start_time": s["start_time"],
             "label": friendly_time(s["start_time"]), "doctor": s["doctor"]} for i, s in enumerate(slots, 1)]


def day_slots(clinic_id: str, day: str, doctor_id: int | None = None) -> list[dict]:
    conn = get_conn()
    sql = ("SELECT s.id, s.start_time, s.is_booked, s.doctor_id, d.name AS doctor, "
           " (SELECT p.name FROM bookings b JOIN patients p ON p.id=b.patient_id WHERE b.slot_id=s.id "
           "  AND b.status IN ('confirmed','completed') ORDER BY b.id DESC LIMIT 1) AS patient, "
           " (SELECT b.source FROM bookings b WHERE b.slot_id=s.id AND b.status='confirmed' ORDER BY b.id DESC LIMIT 1) AS source "
           "FROM slots s JOIN doctors d ON d.id=s.doctor_id WHERE s.clinic_id=? AND date(s.start_time)=?")
    params: list = [clinic_id, day]
    if doctor_id:
        sql += " AND s.doctor_id=?"
        params.append(doctor_id)
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY s.start_time, s.doctor_id", params)]
    conn.close()
    return rows


def book_slot(clinic_id: str, slot_id: int, patient_id: int, service: str, source: str) -> dict:
    """Transaction: mark slot booked + create booking together, or nothing (no double booking)."""
    conn = get_conn()
    try:
        with conn:
            updated = conn.execute(
                "UPDATE slots SET is_booked=1 WHERE id=? AND clinic_id=? AND is_booked=0 AND start_time > ?",
                (slot_id, clinic_id, now_iso())).rowcount
            if not updated:
                return {"error": "That slot is no longer available."}
            booking_id = conn.execute(
                "INSERT INTO bookings (clinic_id, slot_id, patient_id, service, source, created_at) VALUES (?,?,?,?,?,?)",
                (clinic_id, slot_id, patient_id, service, source, now_iso())).lastrowid
            conn.execute("UPDATE waitlist SET status='booked' WHERE clinic_id=? AND patient_id=? AND status!='booked'",
                         (clinic_id, patient_id))
        row = conn.execute("SELECT s.start_time, d.name FROM slots s JOIN doctors d ON d.id=s.doctor_id WHERE s.id=?",
                           (slot_id,)).fetchone()
        return {"booking_id": booking_id, "slot_id": slot_id, "when": slot_label(row[0]),
                "friendly": friendly_time(row[0]), "start_time": row[0], "doctor": row[1], "service": service}
    finally:
        conn.close()


def set_booking_status(clinic_id: str, booking_id: int, status: str) -> dict | None:
    """confirmed -> cancelled / no_show / completed. Frees the slot when cancelled."""
    conn = get_conn()
    try:
        with conn:
            row = conn.execute(
                "SELECT b.*, s.start_time FROM bookings b JOIN slots s ON s.id=b.slot_id WHERE b.id=? AND b.clinic_id=?",
                (booking_id, clinic_id)).fetchone()
            if not row or row["status"] != "confirmed":
                return None
            conn.execute("UPDATE bookings SET status=? WHERE id=?", (status, booking_id))
            if status == "cancelled":
                conn.execute("UPDATE slots SET is_booked=0 WHERE id=?", (row["slot_id"],))
            if status == "completed":
                conn.execute("UPDATE patients SET last_visit=date('now') WHERE id=?", (row["patient_id"],))
        return dict(row)
    finally:
        conn.close()


def upcoming_booking(clinic_id: str, patient_id: int, day: str | None = None, time: str | None = None) -> dict | None:
    """The patient's next booking; if they mentioned a day/time ('my 2:30 tomorrow'), prefer the one that matches."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT b.id, b.service, b.slot_id, s.start_time, d.name AS doctor FROM bookings b JOIN slots s ON s.id=b.slot_id "
        "JOIN doctors d ON d.id=s.doctor_id WHERE b.clinic_id=? AND b.patient_id=? AND b.status='confirmed' "
        "AND s.start_time > ? ORDER BY s.start_time", (clinic_id, patient_id, now_iso())).fetchall()
    conn.close()
    rows = [dict(r) for r in rows]
    for r in rows:
        if (not day or r["start_time"].startswith(day)) and (not time or r["start_time"][11:16] == time):
            return r
    return rows[0] if rows else None


def get_patient(patient_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM patients WHERE id=?", (patient_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_patient(clinic_id: str, name: str, phone: str, channel: str) -> int:
    conn = get_conn()
    with conn:
        pid = conn.execute("INSERT INTO patients (clinic_id, name, phone, preferred_channel) VALUES (?,?,?,?)",
                           (clinic_id, name, phone, channel)).lastrowid
    conn.close()
    return pid


# ---------- One Inbox ----------

def get_or_create_conversation(clinic_id: str, contact_name: str, channel: str,
                               patient_id: int | None = None, lead_id: int | None = None) -> int:
    conn = get_conn()
    with conn:
        row = None
        if patient_id:
            row = conn.execute("SELECT id FROM conversations WHERE clinic_id=? AND patient_id=?",
                               (clinic_id, patient_id)).fetchone()
        elif lead_id:
            row = conn.execute("SELECT id FROM conversations WHERE clinic_id=? AND lead_id=?",
                               (clinic_id, lead_id)).fetchone()
        if row:
            conv_id = row[0]
        else:
            conv_id = conn.execute(
                "INSERT INTO conversations (clinic_id, patient_id, lead_id, contact_name, channel, updated_at)"
                " VALUES (?,?,?,?,?,?)", (clinic_id, patient_id, lead_id, contact_name, channel, now_iso())).lastrowid
    conn.close()
    return conv_id


def owner_conversation(clinic_id: str) -> int:
    """The clinic owner's own WhatsApp thread (morning brief, private feedback alerts)."""
    clinic = get_clinic(clinic_id)
    name = f"{clinic['owner_name']} (owner)"
    conn = get_conn()
    row = conn.execute("SELECT id FROM conversations WHERE clinic_id=? AND contact_name=? AND patient_id IS NULL "
                       "AND lead_id IS NULL ORDER BY id LIMIT 1", (clinic_id, name)).fetchone()
    conn.close()
    return row[0] if row else get_or_create_conversation(clinic_id, name, "whatsapp")


def get_conversation(conversation_id: int) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def add_inbound(conversation_id: int, body: str) -> int:
    conn = get_conn()
    with conn:
        msg_id = conn.execute("INSERT INTO messages (conversation_id, direction, sender, body, created_at) VALUES (?,?,?,?,?)",
                              (conversation_id, "in", "patient", body, now_iso())).lastrowid
        conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now_iso(), conversation_id))
    conn.close()
    return msg_id


def send_message(clinic_id: str, conversation_id: int, agent: str, body: str,
                 meta: dict | None = None, scheduled_for: str | None = None, force_send: bool = False) -> dict:
    """The ONLY way agents send messages. Central rules:
    - staff took over the conversation -> AI stays quiet
    - patient opted out -> nothing is sent
    - agent requires approval -> message waits for staff approval
    - scheduled_for -> queued for later
    """
    conv = get_conversation(conversation_id)
    if conv is None:
        return {"error": "conversation not found"}
    if conv["handled_by"] == "staff" and not force_send:
        trace("blocked", clinic_id=clinic_id, agent=agent, reason="staff_takeover", conversation_id=conversation_id)
        return {"skipped": "staff has taken over this conversation"}
    if conv["patient_id"]:
        patient = get_patient(conv["patient_id"])
        if patient and patient["opted_out"] and not force_send:
            trace("blocked", clinic_id=clinic_id, agent=agent, reason="patient_opted_out", conversation_id=conversation_id)
            return {"skipped": "patient opted out"}

    status = "sent"
    if scheduled_for:
        status = "scheduled"
    elif get_setting(clinic_id, agent).get("require_approval") and not force_send:
        status = "pending_approval"

    conn = get_conn()
    with conn:
        msg_id = conn.execute(
            "INSERT INTO messages (conversation_id, direction, sender, body, status, meta, scheduled_for, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (conversation_id, "out", agent, body, status, json.dumps(meta) if meta else None, scheduled_for, now_iso())
        ).lastrowid
        conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now_iso(), conversation_id))
    conn.close()
    trace("message", clinic_id=clinic_id, agent=agent, to=conv["contact_name"], channel=conv["channel"],
          status=status, body=body, conversation_id=conversation_id, message_id=msg_id,
          meta=meta, scheduled_for=scheduled_for)
    return {"message_id": msg_id, "status": status, "conversation_id": conversation_id}


def approve_message(message_id: int) -> dict | None:
    """Human-in-the-loop: staff approve a prepared message -> it is sent (and streamed live)."""
    conn = get_conn()
    with conn:
        n = conn.execute("UPDATE messages SET status='sent' WHERE id=? AND status='pending_approval'",
                         (message_id,)).rowcount
        row = conn.execute("SELECT m.*, c.clinic_id, c.contact_name, c.channel FROM messages m "
                           "JOIN conversations c ON c.id=m.conversation_id WHERE m.id=?", (message_id,)).fetchone()
    conn.close()
    if not n:
        return None
    trace("message", clinic_id=row["clinic_id"], agent=row["sender"], to=row["contact_name"], channel=row["channel"],
          status="sent", body=row["body"], conversation_id=row["conversation_id"], message_id=message_id,
          meta=json.loads(row["meta"]) if row["meta"] else None, approved=True)
    return {"message_id": message_id, "status": "sent"}


def conversation_history(conversation_id: int, limit: int = 10) -> list[dict]:
    """Long-term memory of a conversation, read back from the database."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT direction, sender, body, meta, status FROM messages WHERE conversation_id=? AND status='sent' "
        "ORDER BY id DESC LIMIT ?", (conversation_id, limit)).fetchall()
    conn.close()
    out = []
    for r in reversed(rows):
        item = {"role": "patient" if r["direction"] == "in" else r["sender"], "text": r["body"]}
        if r["meta"]:
            item["meta"] = json.loads(r["meta"])
        out.append(item)
    return out


def set_opt_out(patient_id: int, opted_out: bool) -> None:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE patients SET opted_out=? WHERE id=?", (int(opted_out), patient_id))
    conn.close()


# ---------- Tasks for the team ----------

def create_task(clinic_id: str, title: str, assignee: str, created_by: str, priority: str = "normal") -> int:
    conn = get_conn()
    with conn:
        task_id = conn.execute(
            "INSERT INTO tasks (clinic_id, title, assignee, priority, created_by, created_at) VALUES (?,?,?,?,?,?)",
            (clinic_id, title, assignee, priority, created_by, now_iso())).lastrowid
    conn.close()
    trace("task", clinic_id=clinic_id, agent=created_by, title=title, assignee=assignee, priority=priority)
    return task_id
