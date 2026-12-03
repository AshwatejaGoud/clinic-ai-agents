# Clinic AI Team — Multi-Agent AI Infrastructure for Clinics

**🔴 Live demo:** https://clinic-ai-agents-qgux.onrender.com

A working prototype of the AI layer behind **ASVIAN** ([asvian.co/ai-agents](https://asvian.co/ai-agents)): ten specialist AI agents that share one **Clinic Brain** and run a clinic's front office across WhatsApp, Instagram, Facebook, SMS, email and website chat.

**Stack:** Python 3.11+ · FastAPI · Gemini (LLM function calling + embeddings) · RAG · NLP (Naive Bayes intent classifier, entity extraction, sentiment) · SQL (SQLite → PostgreSQL) · event-driven agents · Server-Sent Events · TypeScript dashboard · Docker · Cloud Run

| JD skill | Where it is in this repo |
|---|---|
| LLM integration, function calling | `app/agents/base.py` (agent loop), `app/llm.py` |
| RAG pipeline | `app/rag.py` (chunk → embed → vector search), `app/agents/knowledge.py` |
| AI Agents / Agentic AI workflows | `app/agents/*`, `app/events.py` (event bus), `app/orchestrator.py` |
| NLP | `app/nlp.py` (intent classifier, entities, sentiment), extractive QA in `knowledge.py` |
| Python 3.11 + FastAPI | `app/main.py` (REST + SSE), Pydantic validation, async + threadpool |
| SQL | `app/db.py` (schema, transactions), text-to-SQL sandbox in `app/tools.py` |
| TypeScript | `frontend/src/*` → compiled to `static/js` |
| Docker / Cloud Run / GCP | `Dockerfile`, deploy + GCP mapping below |
| Security | multi-tenant isolation, read-only SQL sandbox, PII masking, guardrails |

## The dashboard

- **Speed-to-lead:** tap a sponsored ad, fill the instant form → the agent replies on WhatsApp / Instagram / SMS in milliseconds with real open slots → reply "the second one" → booked.
- **Real moments:** *a patient cancels* (reschedule + old slot refilled from the waitlist on a second phone), *a patient is due for a check-up* (recall waits for your approval), *a patient had a bad visit* (owner alerted first on their own phone).
- **One inbox:** every channel in one list; each thread is rendered in the patient's real app (WhatsApp, Instagram DM, Messenger, iMessage/SMS, email, web chat). Staff take-over, approvals.
- **Clinic map:** hub-and-spoke map; lines light up live as agents work.
- **Agents:** cards with real messages and controls — edit wording, set timing, on/off, approval, try it.
- **A day:** plays 7:00 → 21:04 for real against the data.
- **Owner view:** KPIs, morning brief, approvals, tasks, insurance claims, Clinic Ops text-to-SQL.
- **Live status:** above every phone, a status line shows what the agents are doing right now (NLP result, tool calls with timings, replies), and agent cards light up while they work. All of it is pushed from the server over Server-Sent Events.

## The AI team

| Agent | Triggered by | What it does | Key concept |
|---|---|---|---|
| **Front Desk** | Every inbound message, any channel | Answers enquiries, offers and books slots, cancels, adds to the waitlist, hands over to staff | LLM **tool / function calling**, conversation memory |
| **Knowledge** | Called by Front Desk | Answers from the clinic's own documents and cites the source | **RAG**, agent-to-agent call |
| **Speed-to-lead** | `lead.created` | Replies to new ad or website leads in seconds with open slots | Event-driven |
| **Recalls** | Daily schedule | Finds patients due for a check-up and offers 2 times; **staff approve first** | Human-in-the-loop, idempotent job |
| **No-show & Gap filler** | `booking.cancelled`, `booking.no_show` | Offers freed slots to the waitlist and helps no-shows rebook | Linked workflows |
| **Reviews** | `visit.completed`, `feedback.received` | Asks for a private 1–5 rating first. 4–5 gets the Google review link; 1–3 goes **privately to the owner** with a task | Routing logic |
| **Treatment** | `visit.completed` | Schedules the next-step reminder, such as a crown after a root canal or the next peel | Scheduled messages |
| **Morning Brief** | 07:00 schedule | Owner summary: today's patients, gaps, recalls, and anything needing action | SQL + LLM summarisation |
| **Claims** | `visit.completed` | Drafts the insurance claim for covered treatments and creates a billing task | Event fan-out |
| **Clinic Ops** | Staff questions | "How many no-shows?" → writes SQL, runs it read-only, explains the result; creates team tasks | **Text-to-SQL** with guardrails |

## Architecture

```mermaid
flowchart LR
    subgraph Channels["One Inbox"]
      WA[WhatsApp] & IG[Instagram] & WEB[Web chat] & SMS[SMS] & EM[Email]
    end
    subgraph Sources["Business events"]
      ADS[Ad leads] & CAL[Booking system] & SCH[Scheduler 07:00 / daily]
    end

    Channels -->|POST /inbound| ORCH[Orchestrator<br/>guardrails · opt-out · staff takeover]
    ORCH --> FD[Front Desk agent]
    FD -->|tool call| KN[Knowledge agent · RAG]
    Sources -->|publish| BUS{{Event bus}}
    FD -->|cancel → booking.cancelled| BUS
    BUS --> STL[Speed-to-lead] & GF[Gap filler] & RV[Reviews] & TR[Treatment] & MB[Morning Brief] & RC[Recalls]

    subgraph BRAIN["Clinic Brain (shared by every agent)"]
      PROF[Profile · tone · follow-up rules]
      VEC[(Knowledge base<br/>embeddings + vector search)]
      DB[(Calendar · patients · waitlist<br/>leads · messages · tasks)]
      RULES[Central rules: opt-out · approvals ·<br/>staff takeover · templates]
    end
    FD & KN & STL & GF & RV & TR & MB & RC & OPS[Clinic Ops agent] --- BRAIN
    STAFF[Clinic staff] -->|POST /staff/ask| OPS
```

### Design decisions (and why)

- **Hub and spoke.** Agents never talk to the database directly. They call the **Clinic Brain**, so rules such as opt-out, staff takeover and approval-before-send are enforced in **one place** for every agent.
- **Event-driven orchestration.** Agents don't call each other; they react to events (`booking.cancelled` → Gap filler). Adding a new agent means subscribing it to an event. In production the bus would be **Pub/Sub or Cloud Tasks**, with retries and a dead-letter queue. A depth limit prevents event loops.
- **Deterministic code decides what to do; the LLM writes the words.** Who to message and which slot to offer are business rules (reliable, auditable, cheap). Gemini personalises the message in the clinic's tone and handles open-ended conversation. If the LLM fails, every agent **falls back** to clinic-approved templates.
- **Multi-tenant security.** `clinic_id`, the patient and the conversation come from the request context, **never from the LLM**, so a prompt can't reach another clinic's data. RAG retrieval is filtered by clinic.
- **Least privilege.** Each agent only gets the tools it needs. Clinic Ops can read data, but only through a read-only, per-clinic SQL sandbox.
- **Human in the loop.** Each agent has an on/off switch and an "approval required" toggle. Staff can take over any conversation and the AI stays quiet. Patients can reply STOP to opt out.
- **Observability.** Every request returns a full trace: events, agents, tool calls (with latency), RAG retrievals and messages. Phone numbers are masked.
- **Safety.** Emergency keywords bypass the AI completely (call 108, plus an urgent task for the owner). Prompt-injection patterns are blocked, and no agent gives medical diagnoses.

## RAG pipeline (Knowledge agent)

```
data/knowledge/<clinic>.md → section-aware chunks (500 chars, 80 overlap)
  → Gemini embeddings (RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY) → normalised vectors
  → cosine similarity, top-k = 3, filtered by clinic_id
  → LLM answers ONLY from the retrieved context, cites the source, or says "I don't know"
```

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # optional: add GEMINI_API_KEY (empty = offline mode)
python -m uvicorn app.main:app --reload
```
Frontend source is TypeScript in `frontend/src`; the compiled JS is committed in `static/js`, so no Node is needed to run.
To change the UI: `npm install && npm run build`.
- Dashboard: http://127.0.0.1:8000. Press **▶ Run a day** to watch the full timeline.
- API docs: http://127.0.0.1:8000/docs
- Tests: `python -m pytest -q`

**Mock mode:** without an API key, or if Gemini is unavailable, the system runs fully offline with rule-based agents, templates and local embeddings. The demo and tests never depend on an external API.

## Demo script (5 minutes)

1. **Speed-to-lead:** Book now → Submit → the agent replies with two real slots → reply "the second one please" → booked. Point at the status line above the phone: NLP result → tool call → reply.
2. **Real moments → A patient cancels:** Start → "Sorry, I can't make my 2:30pm tomorrow" → pick a slot → the old 2:30 goes to the waitlist patient on the second phone → "Yes please" → the diary shows *Waitlist filled*.
3. **A patient had a bad visit:** reply "2 - waited 40 minutes" → the owner's phone gets it privately and a call-back task is created.
4. **One inbox:** send the Instagram / email / Facebook samples; take over a thread as staff.
5. **Agents:** switch No-shows off, then cancel again → the event is skipped. Edit wording → the next message uses it.
6. **Owner view:** ask "Leads by source" → see the generated SQL and the result.
7. Reset demo data any time with the ↻ button.

## API (selection)

| Method | Path | Purpose |
|---|---|---|
| POST | `/inbound` | A patient message from any channel → Front Desk |
| POST | `/simulate/{new_lead,cancel,no_show,complete_visit,morning_brief,recalls}` | Fire a business event |
| POST | `/run-day` | Run the full day timeline |
| POST | `/leads` | Ad lead form → Speed-to-lead |
| POST | `/scenarios/{cancel,checkup,bad_visit}` | Real-moment scenarios |
| GET | `/stream?clinic_id=` | Live Server-Sent Events stream |
| POST | `/nlp/analyze` | Intent, entities, sentiment for any text |
| POST | `/reset` | Re-seed demo data |
| POST | `/staff/ask` | Clinic Ops (text-to-SQL) |
| GET | `/clinics/{id}/inbox` · `/conversations/{id}/messages` | One Inbox |
| POST | `/conversations/{id}/takeover` · `/release` · `/staff-reply` | Staff controls |
| POST | `/messages/{id}/approve` | Approve a prepared message |
| PATCH | `/clinics/{id}/agents/{agent}` | Turn an agent on/off, require approval, edit its template |

## Deploy (Docker / Google Cloud Run)

```bash
docker build -t clinic-ai-team . && docker run -p 8080:8080 --env-file .env clinic-ai-team
gcloud run deploy clinic-ai-team --source . --region asia-south1 --allow-unauthenticated \
  --set-env-vars GEMINI_API_KEY=YOUR_KEY
```

## Production roadmap (GCP)

| Prototype | Production |
|---|---|
| SQLite | Cloud SQL / Supabase PostgreSQL with row-level security |
| In-process event bus | Pub/Sub or Cloud Tasks (async, retries, dead-letter queue) |
| Simulated schedule buttons | Cloud Scheduler → `/simulate/...` jobs |
| NumPy vector store | pgvector or Vertex AI Vector Search |
| Knowledge files on disk | Cloud Storage (GCS) + an ingestion pipeline |
| Simulated channels | WhatsApp Business API, Meta webhooks, Twilio, SendGrid |
| Analytics on SQLite | BigQuery with authorized views per clinic |
| API key in an env var | Secret Manager |
| Trace in the API response | Cloud Logging / Trace, plus LLM evaluation (RAGAS: faithfulness, relevance) |

## Project structure

```
app/
  main.py               FastAPI routes (inbox, events, staff, controls)
  orchestrator.py       Entry points: inbound messages, staff questions, simulations, run-a-day
  brain.py              Clinic Brain: profile, calendar, One Inbox, central send rules, tasks, trace
  events.py             Event bus (publish / subscribe)
  rag.py                Chunking, embeddings, vector store, retrieval
  nlp.py                Intent classifier (Naive Bayes), entities, sentiment
  realtime.py           Live stream (Server-Sent Events) to the dashboard
  tools.py              Tools + JSON schemas for Front Desk and Clinic Ops, SQL sandbox
  llm.py                Gemini client + message composer with template fallback
  guardrails.py         Emergency / injection checks, PII masking
  db.py                 Multi-tenant schema + seed data
  agents/
    base.py             Agent loop (Gemini function calling) + fallback
    front_desk.py       Front Desk agent
    knowledge.py        Knowledge agent (RAG)
    clinic_ops.py       Clinic Ops agent (text-to-SQL)
    automations.py      Speed-to-lead, Recalls, Gap filler, Reviews, Treatment, Morning Brief
    registry.py         Agent catalogue for the dashboard
data/knowledge/         One markdown knowledge file per clinic
static/index.html       Dashboard: clinic map, One Inbox, live activity, controls
tests/                  pytest suite (17 tests, including a simulated Gemini tool-calling loop)
frontend/src/            TypeScript dashboard (phones, views, live stream client)
```
