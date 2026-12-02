// Speed-to-lead: a patient taps a sponsored ad and fills the instant form.
// "Message me" -> the agent replies on WhatsApp / Instagram / SMS.  "Call me" -> the AI phones them live.
import { api, esc, timeNow, toast } from "../api.js";
import { CallScreen } from "../call.js";
import { icons } from "../icons.js";
import { onLive } from "../live.js";
import { Phone } from "../phone.js";
import { handleOf, sectionHead, state } from "../state.js";
const NAMES = ["Leo Grant", "Aditi Verma", "Rahul Nair", "Sana Mirza", "Vikram Rao", "Nisha Bhat", "Ananya Iyer"];
export class LeadView {
    constructor() {
        this.title = "Speed-to-lead";
        this.mode = "call";
        this.channel = "whatsapp";
        this.phone = null;
        this.call = null;
        this.off = null;
        this.leadConv = null;
        this.offered = [];
        this.booked = null;
    }
    mount(host) {
        this.host = host;
        const c = state.clinic;
        const svc = c.services.find((s) => /whiten|botox|hydra/i.test(s)) ?? c.services[0];
        const name = NAMES[Math.floor(Math.random() * NAMES.length)];
        host.innerHTML = `
      ${sectionHead("Speed-to-lead · live", "New enquiry.", "Answered in seconds.", "Tap the ad like a patient would. The AI calls them back or messages them within seconds, offers real open slots and books one.")}
      <div class="mode-toggle" id="modeToggle">
        <button data-m="call" class="${this.mode === "call" ? "on" : ""}">${icons.phone} AI calls the lead</button>
        <button data-m="message" class="${this.mode === "message" ? "on" : ""}">${icons.chat} AI messages the lead</button>
      </div>
      <div class="lead-grid">
        <div class="card ad-card">
          <div class="ad-top"><span class="avatar ig-av sm"><span>${esc(c.name.split(" ").map((w) => w[0]).slice(0, 2).join(""))}</span></span>
            <div><b>${handleOf(c.name)}</b><small>Sponsored</small></div><span class="ic">${icons.dots}</span></div>
          <div class="ad-img">
            <div class="ad-art">${icons.sparkle}</div>
            <div class="ad-copy"><span class="ad-kicker">${esc(c.name)}</span><h3>${c.specialty === "Dental" ? "A brighter smile in 60 minutes." : "Glow, without the downtime."}</h3>
            <p>${esc(svc)} · book in two taps</p></div>
          </div>
          <button class="ad-cta" id="adCta"><span>Book now</span><span>›</span></button>
          <form class="instant-form open" id="leadForm">
            <div class="if-head"><b>Get in touch with ${esc(c.name)}</b><small>Your details go only to the clinic</small></div>
            <label>Full name<input name="name" value="${esc(name)}" required></label>
            <label>Phone number<input name="phone" value="9${Math.floor(100000000 + Math.random() * 899999999)}" required></label>
            <label>Treatment<select name="interest">${c.services.map((s) => `<option ${s === svc ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <div class="seg" id="chanSeg"></div>
            <button class="btn navy wide" type="submit" id="leadSubmit"></button>
          </form>
        </div>
        <div class="phone-col" id="leadDevice"></div>
        <div class="lead-side">
          <div class="card week-card" id="weekCard"><div class="eyebrow">This week</div><div class="week" id="week"></div>
            <div class="week-legend"><span><i class="lg free"></i>Open</span><span><i class="lg booked"></i>Booked</span><span><i class="lg offered"></i>Offered</span><span><i class="lg just"></i>Just booked</span></div></div>
          <div class="card timeline-card">
            <div class="eyebrow">This lead</div>
            <div class="tl-row" id="tlNew"><time>—</time><span>New enquiry from your ad</span></div>
            <div class="tl-row" id="tlReplied"><time>—</time><span id="tlRepliedText">Replied</span></div>
            <div class="tl-row" id="tlBooked"><time>—</time><span>Booked</span></div>
            <div class="resp" id="respTime">Waiting for an enquiry…</div>
          </div>
        </div>
      </div>`;
        host.querySelectorAll("#modeToggle button").forEach((b) => b.onclick = () => {
            host.querySelectorAll("#modeToggle button").forEach((x) => x.classList.remove("on"));
            b.classList.add("on");
            this.mode = b.dataset.m;
            this.renderDevice();
        });
        host.querySelector("#adCta").onclick = () => host.querySelector("#leadForm").scrollIntoView({ behavior: "smooth", block: "nearest" });
        host.querySelector("#leadForm").onsubmit = (e) => { e.preventDefault(); this.submit(); };
        this.off = onLive((item) => {
            if (!this.leadConv || item.conversation_id !== this.leadConv)
                return;
            if (item.kind === "message" && item.meta?.offered) {
                this.offered = item.meta.offered.map((o) => o.start_time);
                this.loadWeek();
            }
            if (item.kind === "tool" && item.tool === "book_slot" && !item.result?.error) {
                this.booked = item.result.start_time;
                const when = item.result?.friendly ?? "";
                this.mark("tlBooked", when ? when.split(" ")[0].replace(/^./, (s) => s.toUpperCase()) : timeNow());
                this.loadWeek();
                toast(`Booked: ${item.result?.service} ${when}`);
            }
        });
        this.renderDevice();
        this.loadWeek();
    }
    renderDevice() {
        const c = state.clinic;
        const dev = this.host.querySelector("#leadDevice");
        this.phone?.destroy();
        this.call?.destroy();
        this.phone = null;
        this.call = null;
        dev.innerHTML = "";
        const seg = this.host.querySelector("#chanSeg");
        const submit = this.host.querySelector("#leadSubmit");
        this.host.querySelector("#tlRepliedText").textContent = this.mode === "call" ? "Called back" : "Replied";
        if (this.mode === "call") {
            seg.innerHTML = `<div class="call-note">${icons.phone} The AI will call this number within seconds. Turn your sound on 🔊</div>`;
            submit.textContent = "Call me now";
            this.call = new CallScreen(dev, c.id, c.name);
            this.call.onOffered = (times) => { this.offered = times; this.loadWeek(); };
        }
        else {
            seg.innerHTML = ["whatsapp", "instagram", "sms"].map((ch) => `<button type="button" data-ch="${ch}" class="${ch === this.channel ? "on" : ""}">
        ${icons[ch === "sms" ? "sms" : ch]}${ch === "sms" ? "SMS" : ch === "whatsapp" ? "WhatsApp" : "Instagram"}</button>`).join("");
            submit.textContent = "Message me";
            this.phone = new Phone(dev, { clinicId: c.id, clinicName: c.name, channel: this.channel, label: "The patient's phone" });
            this.phone.clear("Waiting for the patient to submit the ad form…");
            seg.querySelectorAll("button").forEach((b) => b.onclick = () => {
                seg.querySelectorAll("button").forEach((x) => x.classList.remove("on"));
                b.classList.add("on");
                this.channel = b.dataset.ch;
                this.phone.setChannel(this.channel);
                this.phone.clear("Waiting for the patient to submit the ad form…");
            });
        }
    }
    async submit() {
        const form = this.host.querySelector("#leadForm");
        const fd = new FormData(form);
        const btn = this.host.querySelector("#leadSubmit");
        const label = btn.textContent;
        btn.disabled = true;
        btn.textContent = this.mode === "call" ? "Calling…" : "Sending…";
        this.resetTimeline();
        this.mark("tlNew", timeNow());
        try {
            const name = String(fd.get("name"));
            const out = await api.lead({ clinic_id: state.clinic.id, name, phone: String(fd.get("phone")),
                interest: String(fd.get("interest")), source: "instagram_ad", channel: this.mode === "call" ? "voice" : this.channel });
            this.leadConv = out.result.conversation_id;
            if (this.mode === "call")
                await this.call.start(out.result.conversation_id, name);
            else
                await this.phone.open(out.result.conversation_id, true);
            this.mark("tlReplied", timeNow());
            this.host.querySelector("#respTime").innerHTML =
                `${this.mode === "call" ? "Called back" : "Replied"} in <b>${out.result.response_ms ?? out.latency_ms} ms</b> · ${state.mode === "mock" ? "offline AI mode" : "Gemini"}`;
        }
        catch (err) {
            toast(err.message, "err");
        }
        finally {
            btn.disabled = false;
            btn.textContent = label;
        }
    }
    async loadWeek() {
        const box = this.host.querySelector("#week");
        if (!box)
            return;
        const w = await api.week(state.clinic.id);
        const dayName = (d) => new Date(d + "T00:00").toLocaleDateString([], { weekday: "short" });
        const extra = [...this.offered, ...(this.booked ? [this.booked] : [])].map((k) => k.slice(11, 16));
        const times = [...new Set([...w.times, ...extra])].sort();
        box.style.gridTemplateColumns = `48px repeat(${w.days.length}, 1fr)`;
        box.innerHTML = `<span></span>${w.days.map((d) => `<b>${dayName(d)}</b>`).join("")}` + times.map((t) => `<small>${t.replace(/^0/, "")}</small>` + w.days.map((d) => {
            const key = `${d}T${t}`;
            const cls = key === this.booked ? "just" : this.offered.includes(key) ? "offered" : w.cells[key] === "booked" ? "booked"
                : key < w.now ? "past" : w.cells[key];
            return `<div class="wcell ${cls}">${cls === "just" ? "Booked" : cls === "offered" ? "Offered" : ""}</div>`;
        }).join("")).join("");
    }
    mark(id, time) {
        const row = this.host.querySelector(`#${id}`);
        if (!row)
            return;
        row.classList.add("done");
        row.querySelector("time").textContent = time;
    }
    resetTimeline() {
        this.offered = [];
        this.booked = null;
        ["tlNew", "tlReplied", "tlBooked"].forEach((id) => {
            const r = this.host.querySelector(`#${id}`);
            r?.classList.remove("done");
            if (r)
                r.querySelector("time").textContent = "—";
        });
    }
    unmount() { this.phone?.destroy(); this.call?.destroy(); this.off?.(); }
}
