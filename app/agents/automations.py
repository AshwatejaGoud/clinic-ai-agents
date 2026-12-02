"""Event-driven agents. Each one reacts to events from the event bus.

Design choice: deterministic code decides WHAT to do and WHO to contact (reliable,
auditable, cheap); the LLM is used for LANGUAGE (personalising messages, writing the brief).
"""
import time
from datetime import date, datetime, timedelta

from app import brain, config
from app.db import get_conn, now_iso
from app.events import subscribe
from app.llm import compose_message
from app.nlp import friendly_time


def _write(clinic: dict, key: str, channel: str, **facts) -> str:
    return compose_message(brain.template(clinic["id"], key), {"clinic": clinic["name"], **facts},
                           clinic["tone"], channel)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _first(name: str) -> str:
    return name.split()[0]


# ---------- Speed-to-lead ----------

def speed_to_lead(clinic_id: str, payload: dict) -> dict:
    """lead.created -> reply in seconds with the next open slots (leads go cold in minutes)."""
    started = time.perf_counter()
    clinic = brain.get_clinic(clinic_id)
    slots = brain.next_open_slots(clinic_id, 2)
    conv = brain.get_or_create_conversation(clinic_id, payload["name"], payload["channel"], lead_id=payload["lead_id"])
    key = "speed_to_lead_voice" if payload["channel"] == "voice" else "speed_to_lead"
    body = _write(clinic, key, payload["channel"], name=_first(payload["name"]),
                  interest=payload["interest"].lower(), slots=brain.format_slots(slots))
    sent = brain.send_message(clinic_id, conv, "speed_to_lead", body,
                              meta={"offered": brain.offer(slots), "service": payload["interest"], "purpose": "book",
                                    "source": "speed_to_lead"})
    conn = get_conn()
    with conn:
        conn.execute("UPDATE leads SET status='contacted', replied_at=? WHERE id=?", (now_iso(), payload["lead_id"]))
    conn.close()
    return {"conversation_id": conv, "response_ms": round((time.perf_counter() - started) * 1000), **sent}


# ---------- Recalls ----------

def recalls(clinic_id: str, payload: dict) -> dict:
    """schedule.recalls -> patients due for a check-up within 7 days, with no upcoming booking."""
    clinic = brain.get_clinic(clinic_id)
    conn = get_conn()
    sql = ("SELECT * FROM patients p WHERE p.clinic_id=? AND p.recall_due <= ? "
           "AND NOT EXISTS (SELECT 1 FROM bookings b WHERE b.patient_id=p.id AND b.status='confirmed') "
           # Idempotency: don't message the same patient twice in a week if the job runs again.
           "AND NOT EXISTS (SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id "
           "  WHERE c.patient_id=p.id AND m.sender='recalls' AND m.created_at >= ?) ")
    params = [clinic_id, (date.today() + timedelta(days=7)).isoformat(), (date.today() - timedelta(days=7)).isoformat()]
    if payload.get("patient_id"):
        sql += "AND p.id=? "
        params.append(payload["patient_id"])
    due = conn.execute(sql + "ORDER BY p.recall_due LIMIT ?", (*params, payload.get("limit", 6))).fetchall()
    conn.close()
    dental = clinic["specialty"] == "Dental"
    service_label = "6-month clean" if dental else "treatment top-up"
    service = "Check-up & Cleaning" if dental else "Botox"
    results = []
    for p in due:
        if p["opted_out"]:          # respect opt-out before even opening a conversation
            brain.trace("blocked", agent="recalls", reason="patient_opted_out", patient=p["name"])
            results.append({"patient": p["name"], "skipped": "patient opted out"})
            continue
        slots = brain.next_open_slots(clinic_id, 2)
        conv = brain.get_or_create_conversation(clinic_id, p["name"], p["preferred_channel"], patient_id=p["id"])
        body = _write(clinic, "recalls", p["preferred_channel"], name=_first(p["name"]), service=service_label,
                      slots=_cap(brain.format_slots(slots)))
        results.append({"patient": p["name"], **brain.send_message(
            clinic_id, conv, "recalls", body, meta={"offered": brain.offer(slots), "service": service, "purpose": "book",
                                                    "source": "recalls"})})
    return {"patients_due": len(due), "results": results}


# ---------- No-show & gap filler ----------

def fill_cancelled_slot(clinic_id: str, payload: dict) -> dict:
    """booking.cancelled -> offer the freed slot to the first matching patient on the waitlist."""
    clinic = brain.get_clinic(clinic_id)
    conn = get_conn()
    slot = conn.execute("SELECT s.id AS slot_id, s.start_time, d.name AS doctor FROM slots s "
                        "JOIN doctors d ON d.id=s.doctor_id WHERE s.id=? AND s.is_booked=0",
                        (payload["slot_id"],)).fetchone()
    waiting = conn.execute(
        "SELECT w.id, w.service, p.id AS patient_id, p.name, p.preferred_channel FROM waitlist w "
        "JOIN patients p ON p.id=w.patient_id WHERE w.clinic_id=? AND w.status='waiting' AND p.id != ? "
        "ORDER BY (w.service = ?) DESC, w.created_at, w.id LIMIT 1",
        (clinic_id, payload.get("patient_id") or 0, payload.get("service", ""))).fetchone()
    conn.close()
    if not slot or slot["start_time"] <= now_iso():
        return {"skipped": "slot already taken or in the past"}
    if not waiting:
        brain.create_task(clinic_id, f"{friendly_time(slot['start_time'])} opened and the waitlist is empty",
                          "front office", "gap_filler")
        return {"waitlist": "empty"}
    conv = brain.get_or_create_conversation(clinic_id, waiting["name"], waiting["preferred_channel"],
                                            patient_id=waiting["patient_id"])
    body = _write(clinic, "gap_filler", waiting["preferred_channel"], name=_first(waiting["name"]),
                  service=waiting["service"], slots=friendly_time(slot["start_time"]))
    sent = brain.send_message(clinic_id, conv, "gap_filler", body,
                              meta={"offered": brain.offer([dict(slot)]), "service": waiting["service"], "purpose": "book",
                                    "freed_slot": slot["slot_id"]})
    conn = get_conn()
    with conn:
        conn.execute("UPDATE waitlist SET status='offered' WHERE id=?", (waiting["id"],))
    conn.close()
    return {"offered_to": waiting["name"], "slot": friendly_time(slot["start_time"]), "slot_id": slot["slot_id"], **sent}


def rebook_no_show(clinic_id: str, payload: dict) -> dict:
    """booking.no_show -> friendly rebook message with the next open slots."""
    clinic = brain.get_clinic(clinic_id)
    p = brain.get_patient(payload["patient_id"])
    slots = brain.next_open_slots(clinic_id, 2)
    conv = brain.get_or_create_conversation(clinic_id, p["name"], p["preferred_channel"], patient_id=p["id"])
    body = _write(clinic, "no_show", p["preferred_channel"], name=_first(p["name"]), slots=brain.format_slots(slots))
    return brain.send_message(clinic_id, conv, "gap_filler", body,
                              meta={"offered": brain.offer(slots), "service": payload.get("service"), "purpose": "book"})


# ---------- Reviews ----------

def request_feedback(clinic_id: str, payload: dict) -> dict:
    """visit.completed -> ask how the visit went (private rating first, not a public review)."""
    clinic = brain.get_clinic(clinic_id)
    p = brain.get_patient(payload["patient_id"])
    conv = brain.get_or_create_conversation(clinic_id, p["name"], p["preferred_channel"], patient_id=p["id"])
    body = _write(clinic, "reviews_request", p["preferred_channel"], name=_first(p["name"]))
    return brain.send_message(clinic_id, conv, "reviews", body,
                              meta={"awaiting": "rating", "booking_id": payload.get("booking_id")})


def route_feedback(clinic_id: str, payload: dict) -> dict:
    """feedback.received -> happy (4-5): ask for a Google review. Unhappy (1-3): owner first, privately."""
    clinic = brain.get_clinic(clinic_id)
    p = brain.get_patient(payload["patient_id"])
    rating = int(payload["rating"])
    happy = rating >= 4
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO feedback (clinic_id, patient_id, booking_id, rating, comment, sentiment, routed_to, created_at)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (clinic_id, p["id"], payload.get("booking_id"), rating, payload.get("comment"),
                      payload.get("sentiment"), "public_review" if happy else "owner", now_iso()))
    conn.close()
    conv = brain.get_or_create_conversation(clinic_id, p["name"], p["preferred_channel"], patient_id=p["id"])
    if happy:
        body = _write(clinic, "reviews_public", p["preferred_channel"], name=_first(p["name"]), link=clinic["review_link"])
        return {"routed_to": "public_review", **brain.send_message(clinic_id, conv, "reviews", body)}
    comment = payload.get("comment") or "no comment"
    brain.create_task(clinic_id, f"Call {p['name']} - rated their visit {rating}/5: \"{comment}\"",
                      clinic["owner_name"], "reviews", "high")
    owner_conv = brain.owner_conversation(clinic_id)
    brain.send_message(clinic_id, owner_conv, "reviews",
                       f"To you first: {p['name']} rated today's visit {rating}/5 - \"{comment}\". "
                       "Not posted publicly. A call-back task is on your list.", force_send=True)
    body = _write(clinic, "reviews_private", p["preferred_channel"], name=_first(p["name"]), owner=clinic["owner_name"])
    return {"routed_to": "owner", **brain.send_message(clinic_id, conv, "reviews", body)}


# ---------- Treatment follow-up ----------

def schedule_followup(clinic_id: str, payload: dict) -> dict:
    """visit.completed -> if the treatment has a next step (crown after root canal, next peel...), schedule a reminder."""
    clinic = brain.get_clinic(clinic_id)
    rule = clinic["followup_rules"].get(payload.get("service", ""))
    if not rule:
        return {"skipped": f"no follow-up rule for {payload.get('service')}"}
    p = brain.get_patient(payload["patient_id"])
    due = date.today() + timedelta(days=rule["days"])
    conv = brain.get_or_create_conversation(clinic_id, p["name"], p["preferred_channel"], patient_id=p["id"])
    body = _write(clinic, "treatment", p["preferred_channel"], name=_first(p["name"]),
                  next_step=rule["next_step"], due=f"{due:%d %b}")
    return {"next_step": rule["next_step"], **brain.send_message(
        clinic_id, conv, "treatment", body, scheduled_for=(due - timedelta(days=3)).isoformat())}


# ---------- Claims ----------

def prepare_claim(clinic_id: str, payload: dict) -> dict:
    """visit.completed -> if the patient is insured and the service is covered, draft the insurance claim."""
    conn = get_conn()
    p = conn.execute("SELECT name, insurer FROM patients WHERE id=?", (payload["patient_id"],)).fetchone()
    svc = conn.execute("SELECT price, insurance_covered FROM services WHERE clinic_id=? AND name=?",
                       (clinic_id, payload.get("service"))).fetchone()
    if not p or not p["insurer"]:
        conn.close()
        return {"skipped": "patient has no insurance on file"}
    if not svc or not svc["insurance_covered"]:
        conn.close()
        return {"skipped": f"{payload.get('service')} is not covered by insurance"}
    with conn:
        claim_id = conn.execute(
            "INSERT INTO claims (clinic_id, patient_id, booking_id, insurer, service, amount, created_at) VALUES (?,?,?,?,?,?,?)",
            (clinic_id, payload["patient_id"], payload["booking_id"], p["insurer"], payload["service"], svc["price"],
             now_iso())).lastrowid
    conn.close()
    brain.trace("claim", agent="claims", insurer=p["insurer"], service=payload["service"], amount=svc["price"])
    brain.create_task(clinic_id, f"Review claim #{claim_id}: {p['name']} · {payload['service']} · {p['insurer']} · "
                                 f"Rs {svc['price']:,}", "billing", "claims")
    return {"claim_id": claim_id, "insurer": p["insurer"], "amount": svc["price"]}


# ---------- Morning brief ----------

def brief_day() -> date:
    """After clinic hours the brief looks at the next working day (that's what the owner reads at 7:00)."""
    d = date.today() if datetime.now().hour < 18 else date.today() + timedelta(days=1)
    return d + timedelta(days=1) if d.weekday() == 6 else d


def morning_brief_facts(clinic_id: str) -> dict:
    today = brief_day().isoformat()
    conn = get_conn()
    q = lambda sql, *a: conn.execute(sql, (clinic_id, *a)).fetchone()[0]   # noqa: E731
    facts = {
        "appointments": q("SELECT COUNT(*) FROM bookings b JOIN slots s ON s.id=b.slot_id "
                          "WHERE b.clinic_id=? AND b.status IN ('confirmed','completed') AND date(s.start_time)=?", today),
        "gaps": q("SELECT COUNT(*) FROM slots WHERE clinic_id=? AND is_booked=0 AND date(start_time)=? AND start_time > ?",
                  today, now_iso()),
        "recalls_due": q("SELECT COUNT(*) FROM patients WHERE clinic_id=? AND opted_out=0 AND recall_due<=?",
                         (date.today() + timedelta(days=7)).isoformat()),
        "to_approve": q("SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id=m.conversation_id "
                        "WHERE c.clinic_id=? AND m.status='pending_approval'"),
        "unhappy": q("SELECT COUNT(*) FROM feedback WHERE clinic_id=? AND rating<=3"),
        "open_tasks": q("SELECT COUNT(*) FROM tasks WHERE clinic_id=? AND status='open'"),
        "new_leads": q("SELECT COUNT(*) FROM leads WHERE clinic_id=? AND status!='booked'"),
    }
    conn.close()
    return facts


def morning_brief(clinic_id: str, payload: dict) -> dict:
    """schedule.morning (07:00) -> short summary for the owner."""
    clinic = brain.get_clinic(clinic_id)
    f = morning_brief_facts(clinic_id)
    owner = clinic["owner_name"].replace("Dr. ", "Dr ").split()
    hello = f"Good morning, {owner[0]} {owner[1]}." if owner[0] == "Dr" else f"Good morning, {owner[0]}."
    needs = [x for x in [f"{f['to_approve']} messages to approve" if f["to_approve"] else "",
                         f"{f['unhappy']} unhappy feedback" if f["unhappy"] else "",
                         f"{f['new_leads']} leads not booked yet" if f["new_leads"] else ""] if x]
    brief = (f"{hello} {f['appointments']} appointments, {f['gaps']} gaps, {f['recalls_due']} recalls due."
             + (f" Needs you: {', '.join(needs)}." if needs else " Nothing urgent - have a great day!"))
    if not config.MOCK_MODE:
        try:
            from app.llm import generate_text
            brief = generate_text(
                system=f"Write a clinic owner's 7am WhatsApp brief. Tone: {clinic['tone']}. Max 45 words. "
                       "Start with 'Good morning'. Lead with numbers, then what needs action. Use only the numbers given.",
                prompt=f"Owner: {clinic['owner_name']}\nNumbers: {f}") or brief
        except Exception:
            pass
    conv = brain.owner_conversation(clinic_id)
    brain.send_message(clinic_id, conv, "morning_brief", brief, force_send=True)
    return {"brief": brief, "facts": f, "conversation_id": conv}


_registered = False


def register() -> None:
    """Wire agents to events (who listens to what). Safe to call more than once."""
    global _registered
    if _registered:
        return
    _registered = True
    subscribe("lead.created", "speed_to_lead", speed_to_lead)
    subscribe("schedule.recalls", "recalls", recalls)
    subscribe("booking.cancelled", "gap_filler", fill_cancelled_slot)
    subscribe("booking.no_show", "gap_filler", rebook_no_show)
    subscribe("visit.completed", "reviews", request_feedback)
    subscribe("visit.completed", "treatment", schedule_followup)
    subscribe("visit.completed", "claims", prepare_claim)
    subscribe("feedback.received", "reviews", route_feedback)
    subscribe("schedule.morning", "morning_brief", morning_brief)
