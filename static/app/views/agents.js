// Live agents: one card per agent with a real example, a live visual and the clinic's controls.
import { api, esc, toast } from "../api.js";
import { channelIcon, channelLabel, icons } from "../icons.js";
import { onLive } from "../live.js";
import { modal } from "../modal.js";
import { sectionHead, state } from "../state.js";
const TRY = {
    speed_to_lead: "lead", front_desk: "inbox", knowledge: "inbox", recalls: "sim:recalls", gap_filler: "sim:cancel",
    reviews: "sim:complete_visit", treatment: "sim:complete_visit", claims: "sim:complete_visit",
    morning_brief: "sim:morning_brief", clinic_ops: "owner",
};
export class AgentsView {
    constructor(go) {
        this.go = go;
        this.title = "Agents";
        this.off = null;
        this.timer = null;
        this.lastLine = new Map();
    }
    async mount(host) {
        this.host = host;
        host.innerHTML = `${sectionHead("Live agents", "Ten agents,", "ready now.", "Real messages from this clinic's data. Every agent has the same controls: edit wording, set timing, turn on or off.")}
      <div class="agent-cards" id="agentCards"></div>`;
        await this.render();
        this.off = onLive((i) => {
            const names = i.kind === "event" ? i.subscribers ?? [] : i.kind === "rag" ? ["knowledge"] : i.agent ? [i.agent] : [];
            names.forEach((n) => this.glow(n, i));
            if (["message", "task", "claim"].includes(i.kind)) {
                if (this.timer)
                    clearTimeout(this.timer);
                this.timer = window.setTimeout(() => this.render(), 900);
            }
        });
    }
    async render() {
        const cid = state.clinic.id;
        const [agents, ov, slots] = await Promise.all([api.agents(cid), api.overview(cid), api.slots(cid)]);
        const box = this.host.querySelector("#agentCards");
        box.innerHTML = agents.map((a) => this.card(a, ov, slots)).join("") + this.inboxCard(ov);
        this.lastLine.forEach((text, name) => {
            const line = box.querySelector(`[data-live="${name}"]`);
            if (line) {
                line.innerHTML = `<span class="as-dot"></span>${text}`;
                line.classList.add("on", "past");
            }
        });
        box.querySelectorAll("[data-act]").forEach((b) => b.onclick = () => this.action(b.dataset.act, b.dataset.agent, agents));
    }
    /** Light the card up while its agent works, with a one-line description of what it is doing. */
    glow(name, i) {
        const card = this.host.querySelector(`[data-card="${name}"]`);
        if (!card)
            return;
        card.classList.remove("working");
        void card.offsetWidth;
        card.classList.add("working");
        const line = card.querySelector(".live-line");
        const text = i.kind === "event" ? `Woke up on <code>${esc(i.type)}</code>`
            : i.kind === "tool" ? `Calling <code>${esc(i.tool)}()</code> · ${i.ms} ms`
                : i.kind === "message" ? `Sent to ${esc(i.to)} on ${esc(i.channel)}`
                    : i.kind === "rag" ? `Retrieved ${i.retrieved?.length ?? 0} passages from the clinic's documents`
                        : i.kind === "task" ? `Created a task for ${esc(i.assignee)}`
                            : i.kind === "claim" ? `Drafted a ${esc(i.insurer)} claim`
                                : i.kind === "nlp" ? `Understood: ${esc(i.intent)}` : "Working…";
        this.lastLine.set(name, text);
        line.innerHTML = `<span class="as-dot"></span>${text}`;
        line.classList.add("on");
    }
    visual(a, ov, slots) {
        const k = ov.kpis;
        switch (a.name) {
            case "recalls":
                return `<div class="vis-box">${k.recalls_due_month} patients due this month · ${k.recalls_messaged} messaged so far</div>`;
            case "gap_filler": {
                const doc = slots.slots[0]?.doctor_id;
                const rows = slots.slots.filter((s) => s.doctor_id === doc).slice(0, 6);
                return `<div class="slot-grid mini">${rows.map((s) => `<div class="slot ${s.source === "waitlist" ? "filled" : s.is_booked ? "booked" : "free"}">
          <b>${s.start_time.slice(11, 16)}</b>${s.source === "waitlist" ? "<small>Waitlist filled</small>" : ""}</div>`).join("")}</div>`;
            }
            case "reviews": {
                const u = ov.unhappy[0];
                return `<div class="vis-box gold"><span class="eyebrow">To you first</span>${u ? `${esc(u.comment || "No comment")} <small>· ${esc(u.patient)}, ${u.rating}/5</small>` : "Unhappy feedback appears here first, never in public."}</div>`;
            }
            case "speed_to_lead": {
                const l = ov.last_lead;
                const t = (s) => (s ? s.slice(11, 16) : "—");
                return `<div class="vis-box tl">${l ? `<div><time>${t(l.created_at)}</time>New enquiry from your ad</div><div><time>${t(l.replied_at)}</time>Replied</div>
          <div><time>${l.booked_at ? t(l.booked_at) : "—"}</time>${l.booked_at ? "Booked" : "Waiting for reply"}</div>` : "No leads yet - try the Speed-to-lead demo."}</div>`;
            }
            case "morning_brief":
                return ov.last_brief ? `<div class="vis-box">Last sent: ${esc(ov.last_brief.slice(0, 120))}</div>` : "";
            case "claims":
                return `<div class="vis-box">${k.claims_drafted} claims drafted${ov.claims[0] ? ` · latest: ${esc(ov.claims[0].service)}, ${esc(ov.claims[0].insurer)}, Rs ${ov.claims[0].amount}` : ""}</div>`;
            default:
                return "";
        }
    }
    card(a, ov, slots) {
        return `
      <article class="card agent-card ${a.enabled ? "" : "off"}" data-card="${a.name}">
        <div class="ac-head"><span class="circle-ic">${icons[a.icon]}</span><h3>${esc(a.label)}</h3>
          <span class="mn-tag ${a.enabled ? "live" : ""}">${a.enabled ? "Live" : "Off"}</span></div>
        <p class="ac-does">${esc(a.does)}</p>
        ${a.latest
            ? `<div class="latest"><div class="latest-meta"><span class="ch-dot ${a.latest.channel}">${channelIcon(a.latest.channel)}</span>
              Latest · to ${esc(a.latest.contact_name)} · ${esc(a.latest.created_at.slice(11, 16))}${a.latest.status !== "sent" ? ` · <b>${esc(a.latest.status.replace("_", " "))}</b>` : ""}</div>
              <div class="bubble-demo">${esc(a.latest.body)}</div></div>`
            : `<div class="latest"><div class="latest-meta">Example</div><div class="bubble-demo ghost">${esc(a.example)}</div></div>`}
        <div class="live-line" data-live="${a.name}"></div>
        ${this.visual(a, ov, slots)}
        <div class="ac-foot">
          <div class="eyebrow">What you control <span class="sent-count">${a.messages_sent} sent</span></div>
          <div class="ctrls">
            ${Object.keys(a.templates).length ? `<button class="ctrl" data-act="wording" data-agent="${a.name}">${icons.edit} Edit wording</button>` : ""}
            <button class="ctrl" data-act="timing" data-agent="${a.name}">${icons.clock} Set timing</button>
            <button class="ctrl ${a.enabled ? "on" : ""}" data-act="toggle" data-agent="${a.name}">${icons.power} ${a.enabled ? "On" : "Off"}</button>
            ${["recalls", "speed_to_lead", "gap_filler", "reviews", "treatment"].includes(a.name)
            ? `<button class="ctrl ${a.require_approval ? "on" : ""}" data-act="approval" data-agent="${a.name}">${icons.shield} ${a.require_approval ? "Approval on" : "Auto-send"}</button>` : ""}
            <button class="ctrl try" data-act="try" data-agent="${a.name}">${icons.play} Try it</button>
          </div>
        </div>
      </article>`;
    }
    inboxCard(ov) {
        const chans = ["web", "whatsapp", "instagram", "facebook", "email"];
        return `
      <article class="card agent-card">
        <div class="ac-head"><span class="circle-ic">${icons.inbox}</span><h3>One inbox</h3><span class="mn-tag live">Live</span></div>
        <p class="ac-does">Website chat, WhatsApp, Instagram, Facebook and email arrive in one conversation list.</p>
        <div class="chan-row">${chans.map((c) => `<span class="ch-dot ${c}">${channelIcon(c)}</span>`).join('<i></i>')}</div>
        <div class="recent">${(ov.recent_inbound.length ? ov.recent_inbound : [
            { body: "Can I move my Friday appointment?", channel: "whatsapp" }, { body: "Do you take new patients?", channel: "instagram" },
            { body: "How much is a whitening?", channel: "email" }
        ]).map((m) => `<div class="recent-row"><span class="ch-dot ${m.channel}">${channelIcon(m.channel)}</span><span>${esc(m.body)}</span><small>${channelLabel[m.channel]}</small></div>`).join("")}</div>
        <div class="ac-foot"><div class="ctrls"><button class="ctrl try" data-act="try" data-agent="front_desk">${icons.play} Open the inbox</button></div></div>
      </article>`;
    }
    async action(act, name, agents) {
        const a = agents.find((x) => x.name === name);
        const cid = state.clinic.id;
        try {
            if (act === "toggle") {
                await api.updateAgent(cid, name, { enabled: !a.enabled });
                toast(`${a.label} switched ${a.enabled ? "off" : "on"}`);
            }
            else if (act === "approval") {
                await api.updateAgent(cid, name, { require_approval: !a.require_approval });
                toast(a.require_approval ? `${a.label} now sends automatically` : `${a.label} messages now need approval`);
            }
            else if (act === "timing") {
                const v = await modal(`Set timing · ${a.label}`, `<label class="field-lbl">When should this agent act?
          <input id="mTiming" value="${esc(a.timing ?? "")}"></label>`, () => document.getElementById("mTiming").value);
                if (v !== null) {
                    await api.updateAgent(cid, name, { timing: v });
                    toast("Timing saved");
                }
            }
            else if (act === "wording") {
                const keys = Object.keys(a.templates);
                const v = await modal(`Edit wording · ${a.label}`, keys.map((k) => `<label class="field-lbl">${esc(k.replace(/_/g, " "))}
          <textarea data-k="${k}" rows="3">${esc(a.templates[k])}</textarea></label>`).join("") +
                    `<p class="muted small">Placeholders: {name} {clinic} {slots} {service} {interest} {link} {owner} {next_step} {due}. With Gemini on, the AI personalises the tone but keeps every time and link exact.</p>`, () => [...document.querySelectorAll(".modal textarea")].map((t) => [t.dataset.k, t.value]));
                if (v) {
                    for (const [k, t] of v)
                        await api.updateAgent(cid, name, { template: t }, k);
                    toast("Wording saved");
                }
            }
            else if (act === "try") {
                const target = TRY[name];
                if (target.startsWith("sim:")) {
                    await api.simulate(cid, target.slice(4));
                    toast(`${a.label}: running - watch the cards light up`);
                }
                else
                    this.go(target);
            }
            await this.render();
        }
        catch (e) {
            toast(e.message, "err");
        }
    }
    unmount() { this.off?.(); if (this.timer)
        clearTimeout(this.timer); }
}
