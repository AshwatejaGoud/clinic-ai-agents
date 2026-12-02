// A day with the agents: the 7:00 -> 21:04 timeline, played for real.
import { api, esc, sleep, toast } from "../api.js";
import { icons } from "../icons.js";
import { sectionHead, state } from "../state.js";
const STEPS = [
    { key: "brief", time: "7:00", label: "Morning brief", example: "“Good morning, Dr Mei. 14 appointments, 2 gaps, 5 recalls due.”" },
    { key: "recall", time: "9:02", label: "Recall", example: "“Hi Grace, you're due for your 6-month clean. Tue 9:30 or Wed 4:10?”" },
    { key: "cancel", time: "11:40", label: "Cancellation refilled", example: "A cancelled slot is refilled from the waitlist." },
    { key: "review", time: "14:15", label: "Review asked", example: "A review request goes out after a completed visit." },
    { key: "owner", time: "18:30", label: "Feedback to the owner", example: "Unhappy feedback is sent to the owner first, not posted publicly." },
    { key: "after_hours", time: "21:04", label: "After-hours enquiry", example: "An evening enquiry is answered and offered the first slot." },
];
export class DayView {
    constructor() {
        this.title = "A day";
    }
    mount(host) {
        this.host = host;
        host.innerHTML = `
      ${sectionHead("A day with ASVIAN agents", "From first light", "to last call.", "Press play: each step really runs against the clinic's data and you see the actual message each agent sent.")}
      <div class="day-actions"><button class="btn gold" id="playDay">${icons.play} Play the day</button></div>
      <div class="day-line" id="dayLine">${STEPS.map((s) => `
        <div class="day-step" data-k="${s.key}"><span class="day-dot"></span>
          <div class="card day-card"><div class="day-time">${s.time} · ${s.label.toUpperCase()}</div>
            <div class="day-text">${s.example}</div><div class="day-real"></div></div></div>`).join("")}</div>`;
        host.querySelector("#playDay").onclick = () => this.play();
    }
    async play() {
        const btn = this.host.querySelector("#playDay");
        btn.disabled = true;
        btn.innerHTML = `${icons.clock} Running…`;
        this.host.querySelectorAll(".day-step").forEach((s) => { s.classList.remove("done", "active"); s.querySelector(".day-real").innerHTML = ""; });
        try {
            const steps = await api.runDay(state.clinic.id);
            for (const s of steps) {
                const node = this.host.querySelector(`.day-step[data-k="${s.key}"]`);
                node.classList.add("active");
                node.scrollIntoView({ behavior: "smooth", block: "center" });
                await sleep(900);
                const msgs = s.trace.filter((t) => t.kind === "message");
                const extra = s.trace.filter((t) => ["task", "claim", "blocked"].includes(t.kind));
                node.querySelector(".day-real").innerHTML = msgs.map((m) => `<div class="real-msg"><span class="tag">${esc(m.agent.replace(/_/g, " "))} → ${esc(m.to)} · ${esc(m.channel)}${m.status !== "sent" ? ` · ${esc(m.status.replace("_", " "))}` : ""}</span>${esc(m.body)}</div>`).join("")
                    + extra.map((t) => `<div class="real-note">${t.kind === "task" ? `📋 Task for ${esc(t.assignee)}: ${esc(t.title)}`
                        : t.kind === "claim" ? `🧾 Claim drafted: ${esc(t.service)} · ${esc(t.insurer)}` : `⛔ ${esc(t.reason)}`}</div>`).join("")
                    + (s.result?.error ? `<div class="real-note">${esc(s.result.error)}</div>` : "");
                node.classList.remove("active");
                node.classList.add("done");
            }
        }
        catch (e) {
            toast(e.message, "err");
        }
        finally {
            btn.disabled = false;
            btn.innerHTML = `${icons.reset} Play again`;
        }
    }
}
