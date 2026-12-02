"""Front Desk agent: replies to every patient message in the One Inbox (any channel).

Pipeline per message:  NLP (intent + entities + sentiment)  ->  decide  ->  tools  ->  reply
With Gemini: the LLM plans and calls tools itself (function calling).
Offline: the NLP layer drives the same tools, so the demo always works.
"""
from datetime import date

from app import nlp
from app.agents.base import ChatAgent
from app.brain import trace
from app.db import SERVICES, get_conn
from app.tools import ToolContext


class FrontDeskAgent(ChatAgent):
    name = "front_desk"
    label = "Front Desk"
    tool_names = ["ask_knowledge", "find_open_slots", "book_slot", "get_my_booking", "reschedule_booking",
                  "cancel_my_booking", "join_waitlist", "handoff_to_staff"]

    def system_prompt(self, ctx: ToolContext, clinic: dict) -> str:
        services = ", ".join(SERVICES.get(ctx.clinic_id, []))
        return (
            f"You are the front desk of {clinic['name']} ({clinic['specialty']}, {clinic['city']}), chatting on "
            f"{ctx.channel}. Tone: {clinic['tone']}. Today is {date.today():%A %Y-%m-%d}. Services: {services}.\n"
            f"Contact: {ctx.contact_name} ({'existing patient' if ctx.patient_id else 'new contact'}).\n"
            "Rules:\n"
            "- Questions about services, prices, timings, policies or aftercare: call ask_knowledge. Never guess.\n"
            "- To offer times call find_open_slots (count 2) and offer them naturally, e.g. 'Thursday 9:30am or Friday 4:10pm?'.\n"
            "- When the patient picks one (number, day or time), use that option's slot_id from [offered slots].\n"
            "- Moving an appointment: get_my_booking, find_open_slots, then reschedule_booking. Tell them the old slot "
            "goes to the waitlist.\n"
            "- Cancel: cancel_my_booking. Earlier time wanted: join_waitlist.\n"
            "- Complaints, worsening symptoms or anything unsure: handoff_to_staff.\n"
            "- Never diagnose. Write like a friendly chat message: 1-2 short sentences, max 40 words.\n"
            "- On the voice channel you are speaking on a phone call: no emojis, no links, short spoken sentences."
        )

    def mock_run(self, message: str, ctx: ToolContext, clinic: dict, history: list[dict]) -> str:
        services = SERVICES.get(ctx.clinic_id, [])
        a = nlp.analyze(message, services)
        trace("nlp", agent=self.name, conversation_id=ctx.conversation_id, **a.as_dict())
        ents, intent, text = a.entities, a.intent, message.lower()
        first = ctx.contact_name.split()[0]
        last_meta = next((m["meta"] for m in reversed(history) if m.get("meta", {}).get("offered")), None)

        # 1. Reply to an offer ("2", "Friday 3:15 please", "yes")
        if last_meta and intent in ("affirm", "book", "question", "thanks", "reschedule") and \
                (intent == "affirm" or "option" in ents or "time" in ents or "day" in ents):
            pick = nlp.match_option(message, last_meta["offered"], ents)
            if pick:
                return self._confirm(pick, last_meta, ctx, clinic)

        if intent == "greet":
            return f"Hi {first}! This is {clinic['name']}. How can I help you today?"
        if intent == "thanks":
            return "You're welcome, see you soon. Goodbye!" if ctx.channel == "voice" else "You're welcome! See you soon 😊"
        if intent == "cancel":
            r = self.use_tool("cancel_my_booking", {}, ctx)
            return r.get("error") or f"Done - your {r['when']} appointment is cancelled. Want me to find you a new time?"
        if intent == "waitlist":
            r = self.use_tool("join_waitlist", {"service": ents.get("service") or services[0]}, ctx)
            return r.get("note") or r.get("error", "")
        if intent == "human" or a.sentiment <= -0.5 and "pain" not in text:
            self.use_tool("handoff_to_staff", {"reason": message[:120]}, ctx)
            return "I'm sorry about this. I've passed it to our team and someone will message you personally very soon."
        if intent == "reschedule":
            args = {k: ents[k] for k in ("day", "time") if k in ents}
            current = self.use_tool("get_my_booking", args, ctx).get("booking")
            if current:
                r = self.use_tool("find_open_slots", {"count": 2}, ctx)
                ctx.purpose, ctx.service = "reschedule", current["service"]
                return f"No problem. Would {self._options(r)} work instead?"
            intent = "book"
        if intent == "book":
            args = {"count": 2, **({"day": ents["day"]} if "day" in ents else {})}
            r = self.use_tool("find_open_slots", args, ctx)
            ctx.purpose, ctx.service = "book", ents.get("service") or self._lead_interest(ctx) or services[0]
            if any(w in text for w in ("pain", "toothache", "hurt", "ache")):
                return f"I'm sorry you're in pain, {first}. I can book you in first thing: {self._options(r)}?"
            return f"Of course! For {ctx.service}, I have {self._options(r)}. Which works for you?"

        # Everything else -> ask the Knowledge agent (RAG)
        r = self.use_tool("ask_knowledge", {"question": message}, ctx)
        answer = r["answer"].rstrip()
        answer += "" if answer.endswith((".", "!", "?")) else "."
        follow = " Would you like me to book you in?" if "book" not in answer.lower() and r["sources"] else ""
        return answer + follow

    def _confirm(self, pick: dict, meta: dict, ctx: ToolContext, clinic: dict) -> str:
        if meta.get("purpose") == "reschedule" and ctx.patient_id:
            r = self.use_tool("reschedule_booking", {"new_slot_id": pick["slot_id"], "booking_id": meta.get("booking_id")}, ctx)
            if "error" in r:
                return r["error"] + " Here are the latest times - just ask me to reschedule again."
            return f"Done, see you {r['new_booking']['friendly']}. Your old slot has gone to the waitlist."
        ctx.booking_source = "waitlist" if meta.get("freed_slot") else meta.get("source", "front_desk")
        args = {"slot_id": pick["slot_id"], "service": meta.get("service") or SERVICES[ctx.clinic_id][0]}
        if not ctx.patient_id:
            args.update(self._contact_details(ctx))
        r = self.use_tool("book_slot", args, ctx)
        if "error" in r:
            return r["error"] + " Would you like the next available time instead?"
        if ctx.channel == "voice":
            return (f"Perfect, you're booked for {r['service']} {r['friendly']} with {r['doctor']}. "
                    "I'll send the details by text. Anything else I can help with?")
        return f"You're booked! {r['service']} {r['friendly']} with {r['doctor']}. See you then 😊"

    @staticmethod
    def _options(result: dict) -> str:
        whens = [s["when"] for s in result.get("slots", [])]
        return " or ".join(whens) if whens else "no free slots this week"

    @staticmethod
    def _lead_interest(ctx: ToolContext) -> str | None:
        if not ctx.lead_id:
            return None
        conn = get_conn()
        row = conn.execute("SELECT interest FROM leads WHERE id=?", (ctx.lead_id,)).fetchone()
        conn.close()
        return row["interest"] if row else None

    @staticmethod
    def _contact_details(ctx: ToolContext) -> dict:
        if ctx.lead_id:
            conn = get_conn()
            lead = conn.execute("SELECT name, phone FROM leads WHERE id=?", (ctx.lead_id,)).fetchone()
            conn.close()
            return {"patient_name": lead["name"], "phone": lead["phone"]}
        return {"patient_name": ctx.contact_name, "phone": f"via {ctx.channel}"}


front_desk_agent = FrontDeskAgent()
