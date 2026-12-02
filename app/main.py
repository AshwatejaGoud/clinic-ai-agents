"""FastAPI app: REST API, live event stream (SSE) and dashboard for the clinic AI team."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import brain, config, nlp, orchestrator, realtime
from app.agents import automations
from app.agents.registry import AGENTS
from app.db import AGENT_NAMES, DEFAULT_TEMPLATES, SERVICES, SLOT_TIMES, get_conn, init_db, now_iso
from app.events import subscriptions
from app.rag import Embedder, knowledge_base

log = logging.getLogger("uvicorn.error")
CHANNEL_PATTERN = "^(web|whatsapp|instagram|facebook|email|sms|voice)$"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    automations.register()                         # wire agents to events
    realtime.bind_loop(asyncio.get_running_loop())  # for live streaming from worker threads
    app.state.fallback_reason = None
    try:
        app.state.chunks = knowledge_base.ingest_folder()
    except Exception as exc:
        # Graceful degradation: Gemini unavailable (bad key / no quota / no billing) -> keep running in mock mode.
        log.warning("Gemini unavailable, switching to mock mode: %s", str(exc)[:200])
        app.state.fallback_reason = str(exc)[:200]
        config.MOCK_MODE = True
        knowledge_base.embedder = Embedder()
        app.state.chunks = knowledge_base.ingest_folder()
    yield


app = FastAPI(title="Clinic AI Team",
              description="Multi-agent AI infrastructure for clinics: a shared clinic brain, event-driven agents, "
                          "NLP + RAG + LLM tool calling, One Inbox, live streaming and staff controls.",
              version="3.0.0", lifespan=lifespan)


def _clinic_or_404(clinic_id: str) -> dict:
    clinic = brain.get_clinic(clinic_id)
    if not clinic:
        raise HTTPException(status_code=404, detail="Clinic not found")
    return clinic


def _rows(sql: str, *params) -> list[dict]:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, params)]
    conn.close()
    return rows


def _one(sql: str, *params):
    conn = get_conn()
    row = conn.execute(sql, params).fetchone()
    conn.close()
    return row[0] if row else None


async def _traced(clinic_id: str, fn, *args):
    return await run_in_threadpool(orchestrator.traced, clinic_id, fn, *args)


# ---------- Models ----------

class InboundRequest(BaseModel):
    clinic_id: str
    text: str = Field(..., min_length=1, max_length=2000)
    conversation_id: int | None = None
    contact_name: str = Field("Website visitor", max_length=80)
    channel: str = Field("web", pattern=CHANNEL_PATTERN)


class LeadRequest(BaseModel):
    clinic_id: str
    name: str = Field(..., min_length=1, max_length=80)
    phone: str = Field(..., min_length=6, max_length=20)
    interest: str = Field(..., min_length=1, max_length=80)
    source: str = Field("instagram_ad", max_length=40)
    channel: str = Field("whatsapp", pattern=CHANNEL_PATTERN)


class StaffAsk(BaseModel):
    clinic_id: str
    question: str = Field(..., min_length=1, max_length=1000)


class StaffReply(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class AgentSettingsUpdate(BaseModel):
    enabled: bool | None = None
    require_approval: bool | None = None
    template: str | None = Field(None, max_length=600)
    timing: str | None = Field(None, max_length=120)


class TextIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    clinic_id: str = "smile-dental"


# ---------- System ----------

@app.get("/health")
def health():
    return {"status": "ok", "mode": "mock" if config.MOCK_MODE else "gemini",
            "model": None if config.MOCK_MODE else config.GEMINI_MODEL,
            "chunks_indexed": app.state.chunks, "fallback_reason": app.state.fallback_reason}


@app.post("/reset")
def reset():
    """Re-seed the demo data (fresh bookings, waitlist, patients due)."""
    init_db(reset=True)
    return {"ok": True}


@app.get("/stream")
async def stream(clinic_id: str, request: Request):
    """Server-Sent Events: every event, agent step, tool call and message, live."""
    q = realtime.subscribe()

    async def gen():
        try:
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item.get("clinic_id") == clinic_id:
                    yield f"data: {json.dumps(item, default=str)}\n\n"
        finally:
            realtime.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/clinics")
def clinics():
    return [{**c, "services": SERVICES.get(c["id"], [])} for c in brain.list_clinics()]


@app.get("/clinics/{clinic_id}/agents")
def agents(clinic_id: str):
    _clinic_or_404(clinic_id)
    settings = {r["agent"]: r for r in _rows("SELECT * FROM agent_settings WHERE clinic_id=?", clinic_id)}
    counts = {r["sender"]: r["n"] for r in _rows(
        "SELECT m.sender, COUNT(*) AS n FROM messages m JOIN conversations c ON c.id=m.conversation_id "
        "WHERE c.clinic_id=? GROUP BY m.sender", clinic_id)}
    latest = {r["sender"]: r for r in _rows(
        "SELECT m.sender, m.body, m.created_at, m.status, c.contact_name, c.channel FROM messages m "
        "JOIN conversations c ON c.id=m.conversation_id WHERE c.clinic_id=? AND m.direction='out' "
        "AND m.id IN (SELECT MAX(m2.id) FROM messages m2 JOIN conversations c2 ON c2.id=m2.conversation_id "
        "WHERE c2.clinic_id=? AND m2.direction='out' GROUP BY m2.sender)", clinic_id, clinic_id)}
    subs = subscriptions()
    out = []
    for a in AGENTS:
        s = settings.get(a["name"], {})
        templates = {k: brain.template(clinic_id, k) for k in DEFAULT_TEMPLATES if k.split("_")[0] in a["name"]
                     or (a["name"] == "gap_filler" and k == "no_show")}
        out.append({**a, "enabled": bool(s.get("enabled", 1)), "require_approval": bool(s.get("require_approval", 0)),
                    "timing": s.get("timing"), "templates": templates, "messages_sent": counts.get(a["name"], 0),
                    "latest": latest.get(a["name"]),
                    "events": [e for e, names in subs.items() if a["name"] in names]})
    return out


@app.patch("/clinics/{clinic_id}/agents/{agent}")
def update_agent(clinic_id: str, agent: str, body: AgentSettingsUpdate, template_key: str | None = None):
    """Clinic controls: on/off, approval, message wording (per template key) and timing."""
    _clinic_or_404(clinic_id)
    if agent not in AGENT_NAMES:
        raise HTTPException(status_code=404, detail="Unknown agent")
    conn = get_conn()
    with conn:
        for key in {agent, template_key} - {None}:
            conn.execute("INSERT OR IGNORE INTO agent_settings (clinic_id, agent) VALUES (?,?)", (clinic_id, key))
        for field in ("enabled", "require_approval", "timing"):
            value = getattr(body, field)
            if value is not None:
                conn.execute(f"UPDATE agent_settings SET {field}=? WHERE clinic_id=? AND agent=?",
                             (int(value) if isinstance(value, bool) else value, clinic_id, agent))
        if body.template is not None:
            key = template_key or agent
            if key not in DEFAULT_TEMPLATES:
                raise HTTPException(status_code=400, detail="Unknown template")
            try:
                body.template.format(**{k: "x" for k in ("name", "clinic", "slots", "service", "interest", "link",
                                                          "owner", "next_step", "due")})
            except (KeyError, ValueError, IndexError) as e:
                raise HTTPException(status_code=400, detail=f"Template has an unknown placeholder: {e}")
            conn.execute("UPDATE agent_settings SET template=? WHERE clinic_id=? AND agent=?",
                         (body.template or None, clinic_id, key))
    conn.close()
    return {"ok": True}


# ---------- One Inbox ----------

@app.get("/clinics/{clinic_id}/inbox")
def inbox(clinic_id: str):
    _clinic_or_404(clinic_id)
    return _rows(
        "SELECT c.id, c.contact_name, c.channel, c.handled_by, c.updated_at, c.patient_id, c.lead_id, "
        " (SELECT body FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_message, "
        " (SELECT direction FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_direction, "
        " (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.status='pending_approval') AS pending "
        "FROM conversations c WHERE c.clinic_id=? AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=c.id) "
        "ORDER BY c.updated_at DESC, c.id DESC", clinic_id)


@app.get("/conversations/{conversation_id}")
def conversation(conversation_id: int):
    conv = brain.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    msgs = _rows("SELECT id, direction, sender, body, status, meta, scheduled_for, created_at FROM messages "
                 "WHERE conversation_id=? ORDER BY id", conversation_id)
    for m in msgs:
        m["meta"] = json.loads(m["meta"]) if m["meta"] else None
    return {**conv, "messages": msgs}


@app.post("/inbound")
async def inbound(req: InboundRequest):
    """A patient message arrives from any channel (WhatsApp, Instagram, web chat, email, SMS, Facebook)."""
    _clinic_or_404(req.clinic_id)
    return await _traced(req.clinic_id, orchestrator.handle_inbound, req.clinic_id, req.text,
                         req.conversation_id, req.contact_name, req.channel)


@app.post("/conversations/{conversation_id}/takeover")
def takeover(conversation_id: int):
    return _set_handler(conversation_id, "staff")


@app.post("/conversations/{conversation_id}/release")
def release(conversation_id: int):
    return _set_handler(conversation_id, "ai")


def _set_handler(conversation_id: int, who: str):
    conv = brain.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conn = get_conn()
    with conn:
        conn.execute("UPDATE conversations SET handled_by=? WHERE id=?", (who, conversation_id))
    conn.close()
    brain.trace("handoff", clinic_id=conv["clinic_id"], conversation_id=conversation_id, handled_by=who)
    return {"conversation_id": conversation_id, "handled_by": who}


@app.post("/conversations/{conversation_id}/staff-reply")
def staff_reply(conversation_id: int, body: StaffReply):
    conv = brain.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return brain.send_message(conv["clinic_id"], conversation_id, "staff", body.text, force_send=True)


@app.post("/messages/{message_id}/approve")
def approve(message_id: int):
    """Human-in-the-loop: staff approve a message an agent prepared."""
    result = brain.approve_message(message_id)
    if not result:
        raise HTTPException(status_code=404, detail="No pending message with that id")
    return result


# ---------- Agents in action ----------

@app.post("/leads")
async def new_lead(req: LeadRequest):
    """A lead form from an ad (Instagram / Facebook / Google) -> Speed-to-lead replies instantly."""
    _clinic_or_404(req.clinic_id)
    return await _traced(req.clinic_id, orchestrator.create_lead, req.clinic_id, req.name, req.phone,
                         req.interest, req.source, req.channel)


@app.post("/scenarios/{kind}")
async def scenario(kind: str, clinic_id: str):
    """Real moments: cancel | checkup | bad_visit."""
    _clinic_or_404(clinic_id)
    return await _traced(clinic_id, orchestrator.scenario, clinic_id, kind)


@app.post("/simulate/{kind}")
async def simulate(kind: str, clinic_id: str):
    """Fire a business event: new_lead, cancel, no_show, complete_visit, morning_brief, recalls."""
    _clinic_or_404(clinic_id)
    return await _traced(clinic_id, orchestrator.simulate, clinic_id, kind)


@app.post("/run-day")
async def run_day(clinic_id: str):
    _clinic_or_404(clinic_id)
    return await run_in_threadpool(orchestrator.run_day, clinic_id)


@app.post("/staff/ask")
async def staff_ask(req: StaffAsk):
    _clinic_or_404(req.clinic_id)
    return await _traced(req.clinic_id, orchestrator.staff_ask, req.clinic_id, req.question)


@app.post("/nlp/analyze")
def nlp_analyze(body: TextIn):
    """See what the NLP layer understands: intent, confidence, entities, sentiment."""
    a = nlp.analyze(body.text, SERVICES.get(body.clinic_id, []))
    return {**a.as_dict(), "all_intents": a.scores}


@app.post("/rag/search")
def rag_search(body: TextIn):
    return {"query": body.text, "results": brain.search_knowledge(body.clinic_id, body.text)}


# ---------- Owner view ----------

@app.get("/clinics/{clinic_id}/slots")
def slots(clinic_id: str, day: str | None = None):
    _clinic_or_404(clinic_id)
    d = day or (date.today() + timedelta(days=1)).isoformat()
    return {"day": d, "slots": brain.day_slots(clinic_id, d)}


@app.get("/clinics/{clinic_id}/week")
def week(clinic_id: str):
    """This week's diary (Mon-Fri style grid) for the call demo: free / booked per time."""
    _clinic_or_404(clinic_id)
    days, d = [], date.today()
    while len(days) < 5:
        if d.weekday() != 6:
            days.append(d.isoformat())
        d += timedelta(days=1)
    times = ["09:00", "09:30", "11:00", "12:00", "14:30", "16:00"]
    rows = _rows("SELECT start_time, MIN(is_booked) AS all_booked FROM slots WHERE clinic_id=? AND date(start_time) "
                 "BETWEEN ? AND ? GROUP BY start_time", clinic_id, days[0], days[-1])
    status = {r["start_time"]: ("booked" if r["all_booked"] else "free") for r in rows}
    return {"days": days, "times": times,
            "cells": {f"{day}T{t}": status.get(f"{day}T{t}", "closed") for day in days for t in SLOT_TIMES},
            "now": now_iso()}


@app.get("/clinics/{clinic_id}/overview")
def overview(clinic_id: str):
    _clinic_or_404(clinic_id)
    facts = automations.morning_brief_facts(clinic_id)
    month_end = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1).isoformat()
    leads = _rows("SELECT created_at, replied_at, booked_at, status FROM leads WHERE clinic_id=?", clinic_id)
    return {
        "kpis": {
            **facts,
            "recalls_due_month": _one("SELECT COUNT(*) FROM patients WHERE clinic_id=? AND recall_due < ?", clinic_id, month_end),
            "recalls_messaged": _one("SELECT COUNT(DISTINCT c.patient_id) FROM messages m JOIN conversations c "
                                     "ON c.id=m.conversation_id WHERE c.clinic_id=? AND m.sender='recalls' "
                                     "AND m.status='sent'", clinic_id),
            "waitlist": _one("SELECT COUNT(*) FROM waitlist WHERE clinic_id=? AND status='waiting'", clinic_id),
            "leads_total": len(leads), "leads_booked": sum(1 for l in leads if l["status"] == "booked"),
            "avg_rating": _one("SELECT ROUND(AVG(rating),1) FROM feedback WHERE clinic_id=?", clinic_id),
            "claims_drafted": _one("SELECT COUNT(*) FROM claims WHERE clinic_id=?", clinic_id),
            "ai_messages": _one("SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id=m.conversation_id "
                                "WHERE c.clinic_id=? AND m.direction='out' AND m.sender NOT IN ('staff')", clinic_id),
        },
        "tasks": _rows("SELECT id, title, assignee, priority, created_by FROM tasks WHERE clinic_id=? AND status='open' "
                       "ORDER BY id DESC LIMIT 8", clinic_id),
        "pending_approvals": _rows(
            "SELECT m.id, m.sender, m.body, c.contact_name, c.channel, c.id AS conversation_id FROM messages m "
            "JOIN conversations c ON c.id=m.conversation_id WHERE c.clinic_id=? AND m.status='pending_approval' "
            "ORDER BY m.id", clinic_id),
        "claims": _rows("SELECT c.id, p.name AS patient, c.insurer, c.service, c.amount, c.status FROM claims c "
                        "JOIN patients p ON p.id=c.patient_id WHERE c.clinic_id=? ORDER BY c.id DESC LIMIT 5", clinic_id),
        "events": _rows("SELECT type, handled_by, created_at FROM events WHERE clinic_id=? ORDER BY id DESC LIMIT 10",
                        clinic_id),
        "last_brief": _one("SELECT m.body FROM messages m JOIN conversations c ON c.id=m.conversation_id "
                           "WHERE c.clinic_id=? AND m.sender='morning_brief' ORDER BY m.id DESC LIMIT 1", clinic_id),
        "last_lead": (_rows("SELECT name, source, interest, status, created_at, replied_at, booked_at FROM leads "
                            "WHERE clinic_id=? ORDER BY id DESC LIMIT 1", clinic_id) or [None])[0],
        "unhappy": _rows("SELECT p.name AS patient, f.rating, f.comment FROM feedback f JOIN patients p ON p.id=f.patient_id "
                         "WHERE f.clinic_id=? AND f.rating<=3 ORDER BY f.id DESC LIMIT 1", clinic_id),
        "recent_inbound": _rows("SELECT m.body, c.channel, c.contact_name FROM messages m JOIN conversations c "
                                "ON c.id=m.conversation_id WHERE c.clinic_id=? AND m.direction='in' ORDER BY m.id DESC LIMIT 3",
                                clinic_id),
        "now": now_iso(),
    }


@app.post("/tasks/{task_id}/done")
def task_done(task_id: int):
    conn = get_conn()
    with conn:
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (task_id,))
    conn.close()
    return {"ok": True}


@app.middleware("http")
async def no_cache_for_ui(request: Request, call_next):
    """Always serve the latest dashboard files (no stale JavaScript from the browser cache)."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/static", StaticFiles(directory=config.BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(config.BASE_DIR / "static" / "index.html")
