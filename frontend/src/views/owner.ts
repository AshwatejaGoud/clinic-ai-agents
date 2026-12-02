// Owner view: KPIs, the morning brief, approvals, tasks, claims and the Clinic Ops assistant (text-to-SQL).
import { api, esc, toast } from "../api.js";
import { icons } from "../icons.js";
import { onLive } from "../live.js";
import { sectionHead, state, View } from "../state.js";

const QUESTIONS = ["Which doctor is busiest?", "Leads by source", "How many no-shows?", "Revenue by service",
  "Claims by insurer", "Who is due for a recall?", "Occupancy this week"];

export class OwnerView implements View {
  title = "Owner view";
  private host!: HTMLElement;
  private off: (() => void) | null = null;
  private timer: number | null = null;

  async mount(host: HTMLElement): Promise<void> {
    this.host = host;
    host.innerHTML = `
      ${sectionHead("Owner view", "Your clinic,", "at a glance.", "Live numbers from the database, what needs you, and an assistant that answers questions with SQL.")}
      <div class="kpis" id="kpis"></div>
      <div class="owner-grid">
        <div class="col">
          <div class="card brief-card"><div class="eyebrow">${icons.sunrise} Morning brief</div><p id="briefText" class="brief-text"></p>
            <button class="btn navy sm" id="sendBrief">Send the 7:00 brief now</button></div>
          <div class="card"><div class="eyebrow">${icons.clipboard} Clinic Ops assistant · text-to-SQL</div>
            <div class="chips">${QUESTIONS.map((q) => `<button class="chip" data-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>
            <form class="ops-ask" id="opsForm"><input id="opsQ" placeholder="Ask about bookings, leads, feedback, claims…"><button class="btn gold">Ask</button></form>
            <div id="opsOut" class="ops-out"></div></div>
        </div>
        <div class="col">
          <div class="card"><div class="eyebrow">${icons.shield} Needs your approval</div><div id="approvals"></div></div>
          <div class="card"><div class="eyebrow">${icons.clipboard} Team tasks</div><div id="tasks"></div></div>
          <div class="card"><div class="eyebrow">${icons.file} Insurance claims</div><div id="claims"></div></div>
        </div>
      </div>`;
    (host.querySelector("#sendBrief") as HTMLButtonElement).onclick = async () => {
      await api.simulate(state.clinic.id, "morning_brief"); toast("Morning brief sent to the owner's WhatsApp"); this.load();
    };
    host.querySelectorAll<HTMLButtonElement>(".chip[data-q]").forEach((b) => b.onclick = () => this.ask(b.dataset.q!));
    (host.querySelector("#opsForm") as HTMLFormElement).onsubmit = (e) => {
      e.preventDefault(); const q = (host.querySelector("#opsQ") as HTMLInputElement).value.trim(); if (q) this.ask(q);
    };
    this.off = onLive((i) => {
      if (["message", "task", "claim"].includes(i.kind)) { if (this.timer) clearTimeout(this.timer); this.timer = window.setTimeout(() => this.load(), 700); }
    });
    await this.load();
  }

  private async load(): Promise<void> {
    const ov = await api.overview(state.clinic.id);
    const k = ov.kpis;
    const tiles: [string, string | number, string][] = [
      ["Appointments", k.appointments, "today / next day"], ["Open gaps", k.gaps, "still bookable"],
      ["Recalls due", k.recalls_due, "next 7 days"], ["Leads booked", `${k.leads_booked}/${k.leads_total}`, "from ads"],
      ["Avg rating", k.avg_rating ?? "-", "private feedback"], ["AI messages", k.ai_messages, "sent by agents"],
      ["Waitlist", k.waitlist, "patients waiting"], ["Claims", k.claims_drafted, "drafted"],
    ];
    (this.host.querySelector("#kpis") as HTMLElement).innerHTML = tiles.map(([l, v, s]) =>
      `<div class="kpi"><small>${l}</small><b>${v}</b><span>${s}</span></div>`).join("");
    (this.host.querySelector("#briefText") as HTMLElement).textContent = ov.last_brief ?? "Not sent yet today.";
    const appr = this.host.querySelector("#approvals") as HTMLElement;
    appr.innerHTML = ov.pending_approvals.length ? ov.pending_approvals.map((m: any) => `
      <div class="pending-msg"><small>${esc(m.sender)} → ${esc(m.contact_name)} · ${esc(m.channel)}</small><p>${esc(m.body)}</p>
      <button class="btn navy sm" data-ap="${m.id}">Approve &amp; send</button></div>`).join("") : `<p class="muted">Nothing waiting. Recall messages appear here before they go out.</p>`;
    appr.querySelectorAll<HTMLButtonElement>("[data-ap]").forEach((b) => b.onclick = async () => { await api.approve(+b.dataset.ap!); toast("Sent"); this.load(); });
    const tasks = this.host.querySelector("#tasks") as HTMLElement;
    tasks.innerHTML = ov.tasks.length ? ov.tasks.map((t: any) => `
      <div class="task ${t.priority}"><button class="tick" data-t="${t.id}" title="Mark done">${icons.check}</button>
        <div><b>${esc(t.title)}</b><small>${esc(t.assignee)} · from ${esc(t.created_by.replace(/_/g, " "))} agent</small></div></div>`).join("")
      : `<p class="muted">No open tasks.</p>`;
    tasks.querySelectorAll<HTMLButtonElement>("[data-t]").forEach((b) => b.onclick = async () => { await api.taskDone(+b.dataset.t!); this.load(); });
    (this.host.querySelector("#claims") as HTMLElement).innerHTML = ov.claims.length ? `<table class="tbl"><tr><th>Patient</th><th>Service</th><th>Insurer</th><th>Rs</th></tr>
      ${ov.claims.map((c: any) => `<tr><td>${esc(c.patient)}</td><td>${esc(c.service)}</td><td>${esc(c.insurer)}</td><td>${c.amount.toLocaleString("en-IN")}</td></tr>`).join("")}</table>`
      : `<p class="muted">Claims are drafted automatically after covered visits.</p>`;
  }

  private async ask(q: string): Promise<void> {
    const out = this.host.querySelector("#opsOut") as HTMLElement;
    out.innerHTML = `<div class="muted">Thinking…</div>`;
    try {
      const res = await api.staffAsk(state.clinic.id, q);
      const tool = res.trace.find((t: any) => t.kind === "tool" && t.tool === "run_readonly_sql");
      const rows = tool?.result?.rows ?? [];
      const cols = tool?.result?.columns ?? [];
      out.innerHTML = `<div class="ops-q">${esc(q)}</div>
        ${tool ? `<pre class="sql">${esc(tool.args.query)}</pre>` : ""}
        ${rows.length ? `<table class="tbl"><tr>${cols.map((c: string) => `<th>${esc(c)}</th>`).join("")}</tr>${rows.map((r: any) =>
          `<tr>${cols.map((c: string) => `<td>${esc(r[c])}</td>`).join("")}</tr>`).join("")}</table>` : `<p>${esc(res.result.answer)}</p>`}`;
    } catch (e: any) { out.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
  }

  unmount(): void { this.off?.(); if (this.timer) clearTimeout(this.timer); }
}
