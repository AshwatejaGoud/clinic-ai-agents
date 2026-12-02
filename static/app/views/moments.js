// "Real moments, handled": three live scenarios with real phones and real data.
import { api, el, esc, sleep, toast } from "../api.js";
import { icons } from "../icons.js";
import { onLive } from "../live.js";
import { Phone } from "../phone.js";
import { sectionHead, state } from "../state.js";
const SCENES = {
    cancel: {
        tab: "A patient cancels",
        steps: [["inbound", "Patient messages on WhatsApp"], ["nlp", "NLP reads intent <b>reschedule</b> + day/time"],
            ["offer", "Front Desk offers two real open slots"], ["moved", "Patient picks one, booking is moved"],
            ["event", "<code>booking.cancelled</code> published"], ["gap", "Gap filler offers the old slot to the waitlist"],
            ["filled", "Waitlist patient says yes, slot refilled"]],
    },
    checkup: {
        tab: "A patient is due for a check-up",
        steps: [["recall", "Recalls agent finds a patient due"], ["approval", "Message waits for <b>your approval</b>"],
            ["sent", "Approved and sent on WhatsApp"], ["nlp", "Patient replies, NLP picks the option"], ["booked", "Front Desk books it"]],
    },
    bad_visit: {
        tab: "A patient had a bad visit",
        steps: [["visit", "Visit completed, <code>visit.completed</code> published"],
            ["fanout", "Reviews, Treatment and Claims agents react"], ["ask", "Patient is asked privately for a 1-5 rating"],
            ["rating", "Patient replies (NLP: rating + sentiment)"], ["owner", "Unhappy: owner alerted first, not posted publicly"],
            ["task", "Call-back task created for the owner"]],
    },
};
export class MomentsView {
    constructor() {
        this.title = "Real moments";
        this.kind = "cancel";
        this.phones = [];
        this.off = null;
        this.ctx = {};
    }
    mount(host) {
        this.host = host;
        host.innerHTML = `
      ${sectionHead("See it in action", "Real moments,", "handled.", "Each scenario runs on the live clinic data. Start one and watch the agents hand work to each other.")}
      <div class="pills" id="momentTabs">${Object.keys(SCENES).map((k) => `<button data-k="${k}" class="${k === this.kind ? "on" : ""}">${SCENES[k].tab}</button>`).join("")}</div>
      <div id="momentBody"></div>`;
        host.querySelectorAll("#momentTabs button").forEach((b) => b.onclick = () => {
            host.querySelectorAll("#momentTabs button").forEach((x) => x.classList.remove("on"));
            b.classList.add("on");
            this.kind = b.dataset.k;
            this.renderScene();
        });
        this.off = onLive((item) => this.onLive(item));
        this.renderScene();
    }
    renderScene() {
        this.phones.forEach((p) => p.destroy());
        this.phones = [];
        this.ctx = {};
        const body = this.host.querySelector("#momentBody");
        const scene = SCENES[this.kind];
        body.innerHTML = `
      <div class="moment-grid ${this.kind}">
        <div class="phones" id="mPhones"></div>
        <div class="moment-side">
          <button class="btn gold wide" id="mStart">${icons.play} Start: ${scene.tab.toLowerCase()}</button>
          <div id="mExtra"></div>
        </div>
      </div>`;
        const phonesHost = body.querySelector("#mPhones");
        const c = state.clinic;
        if (this.kind === "cancel") {
            this.phones.push(new Phone(phonesHost, { clinicId: c.id, clinicName: c.name, label: "Patient with a booking" }));
            this.phones.push(new Phone(phonesHost, { clinicId: c.id, clinicName: c.name, label: "Patient on the waitlist" }));
        }
        else if (this.kind === "checkup") {
            this.phones.push(new Phone(phonesHost, { clinicId: c.id, clinicName: c.name, label: "Patient due for a check-up" }));
        }
        else {
            this.phones.push(new Phone(phonesHost, { clinicId: c.id, clinicName: c.name, label: "Patient after the visit" }));
            this.phones.push(new Phone(phonesHost, { clinicId: c.id, clinicName: c.name, owner: true, label: `${esc(c.name)} owner's phone` }));
        }
        this.phones.forEach((p) => p.clear("Press Start to begin"));
        body.querySelector("#mStart").onclick = () => this.start();
    }
    step(k) { this.host.querySelector(`#mSteps li[data-k="${k}"]`)?.classList.add("done"); }
    async start() {
        const btn = this.host.querySelector("#mStart");
        btn.disabled = true;
        this.host.querySelectorAll("#mSteps li").forEach((li) => li.classList.remove("done"));
        const extra = this.host.querySelector("#mExtra");
        extra.innerHTML = "";
        try {
            const out = await api.scenario(state.clinic.id, this.kind);
            const r = out.result;
            if (r.error) {
                toast(r.error, "err");
                return;
            }
            this.ctx = r;
            if (this.kind === "cancel") {
                await this.phones[0].open(r.patient_conversation);
                await this.phones[1].open(r.waitlist_conversation);
                extra.innerHTML = `<div class="card"><div class="eyebrow">Tomorrow's diary · ${esc(r.waitlist_patient ?? "")} is on the waitlist</div><div id="slotGrid" class="slot-grid"></div></div>`;
                await this.loadGrid();
                await sleep(300);
                await this.phones[0].autoType(r.opening_message);
            }
            else if (this.kind === "checkup") {
                this.step("recall");
                await this.phones[0].open(r.patient_conversation);
                this.step("approval");
                const pending = (await api.conversation(r.patient_conversation)).messages.find((m) => m.status === "pending_approval");
                extra.innerHTML = `<div class="card approval"><div class="eyebrow">${icons.shield} Awaiting your approval</div>
          <div class="appr-msg">${esc(pending?.body ?? "")}</div>
          <div class="appr-meta">Recalls agent · to ${esc(r.patient)} on WhatsApp</div>
          <button class="btn navy" id="approveBtn">${icons.check} Approve &amp; send</button></div>`;
                extra.querySelector("#approveBtn").onclick = async () => {
                    if (!pending)
                        return;
                    await api.approve(pending.id);
                    this.step("sent");
                    extra.querySelector(".approval")?.classList.add("approved");
                    extra.querySelector("#approveBtn").outerHTML = `<div class="ok-note">${icons.check} Sent</div>`;
                };
            }
            else {
                this.step("visit");
                this.step("fanout");
                await this.phones[0].open(r.patient_conversation, true);
                await this.phones[1].open(r.owner_conversation);
                this.step("ask");
                extra.innerHTML = `<div class="card"><div class="eyebrow">Try either reply</div>
          <div class="chips">${r.suggested_replies.map((s) => `<button class="chip" data-t="${esc(s)}">${esc(s)}</button>`).join("")}</div></div>`;
                extra.querySelectorAll(".chip").forEach((b) => b.onclick = () => this.phones[0].autoType(b.dataset.t));
            }
        }
        catch (e) {
            toast(e.message, "err");
        }
        finally {
            btn.disabled = false;
            btn.innerHTML = `${icons.reset} Run again with another patient`;
        }
    }
    async loadGrid() {
        const grid = this.host.querySelector("#slotGrid");
        if (!grid || !this.ctx.slot_id_hint)
            return;
        const day = this.ctx.slot_id_hint.slice(0, 10);
        const data = await api.slots(state.clinic.id, day);
        const doc = data.slots.find((s) => s.start_time === this.ctx.slot_id_hint)?.doctor_id;
        const rows = data.slots.filter((s) => s.doctor_id === doc && s.start_time.slice(11, 16) >= "12:00").slice(0, 9);
        grid.innerHTML = rows.map((s) => {
            const t = s.start_time.slice(11, 16);
            const cls = s.source === "waitlist" ? "filled" : s.is_booked ? "booked" : "free";
            const lbl = s.source === "waitlist" ? "Waitlist filled" : s.is_booked ? esc((s.patient || "").split(" ")[0]) : "Open";
            return `<div class="slot ${cls} ${s.start_time === this.ctx.slot_id_hint ? "focus" : ""}"><b>${t}</b><small>${lbl}</small></div>`;
        }).join("");
    }
    onLive(item) {
        const r = this.ctx;
        if (!r || !Object.keys(r).length)
            return;
        const conv = item.conversation_id;
        if (this.kind === "cancel") {
            if (item.kind === "inbound" && conv === r.patient_conversation)
                this.step("inbound");
            if (item.kind === "nlp" && conv === r.patient_conversation)
                this.step("nlp");
            if (item.kind === "message" && conv === r.patient_conversation && item.meta?.purpose === "reschedule")
                this.step("offer");
            if (item.kind === "tool" && item.tool === "reschedule_booking" && !item.result?.error) {
                this.step("moved");
                setTimeout(() => this.loadGrid(), 400);
            }
            if (item.kind === "event" && item.type === "booking.cancelled")
                this.step("event");
            if (item.kind === "message" && item.agent === "gap_filler") {
                this.step("gap");
                if (conv !== r.waitlist_conversation)
                    this.phones[1].open(conv, false); // waitlist patient differs
                setTimeout(() => this.showWaitlistHint(), 1600);
            }
            if (item.kind === "tool" && item.tool === "book_slot" && conv === this.phones[1].conversationId && !item.result?.error) {
                this.step("filled");
                setTimeout(() => this.loadGrid(), 300);
            }
        }
        else if (this.kind === "checkup") {
            if (item.kind === "nlp" && conv === r.patient_conversation)
                this.step("nlp");
            if (item.kind === "tool" && item.tool === "book_slot" && conv === r.patient_conversation && !item.result?.error)
                this.step("booked");
        }
        else {
            if (item.kind === "nlp" && item.agent === "reviews")
                this.step("rating");
            if (item.kind === "message" && conv === r.owner_conversation)
                this.step("owner");
            if (item.kind === "task" && item.agent === "reviews")
                this.step("task");
        }
    }
    showWaitlistHint() {
        const extra = this.host.querySelector("#mExtra .card");
        if (!extra || extra.querySelector(".chips"))
            return;
        const box = el("div", "chips", `<span class="hint">Reply as the waitlist patient:</span><button class="chip">Yes please</button>`);
        extra.appendChild(box);
        box.querySelector("button").onclick = () => this.phones[1].autoType("Yes please");
    }
    unmount() { this.phones.forEach((p) => p.destroy()); this.off?.(); }
}
