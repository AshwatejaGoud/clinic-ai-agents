// One Inbox: every channel in one list. The selected thread is shown on the patient's own app.
import { api, Channel, InboxRow, el, esc, toast } from "../api.js";
import { channelIcon, channelLabel, icons } from "../icons.js";
import { onLive } from "../live.js";
import { Phone } from "../phone.js";
import { sectionHead, state, View } from "../state.js";

const SAMPLES: { channel: Channel; name: string; text: string }[] = [
  { channel: "whatsapp", name: "Grace Thomas", text: "Can I move my Friday appointment?" },
  { channel: "instagram", name: "Riya Kapoor", text: "Do you take new patients?" },
  { channel: "email", name: "Arjun Shetty", text: "How much is a whitening?" },
  { channel: "facebook", name: "Meera Das", text: "Hi, I'd like to book if there's room this week." },
  { channel: "sms", name: "Kiran Joshi", text: "Is there parking at the clinic?" },
  { channel: "web", name: "Website visitor", text: "Hi, I've got a toothache. Is anyone there?" },
];

export class InboxView implements View {
  title = "One inbox";
  private phone: Phone | null = null;
  private rows: InboxRow[] = [];
  private selected: number | null = null;
  private filter = "all";
  private off: (() => void) | null = null;
  private host!: HTMLElement;
  private refreshTimer: number | null = null;

  async mount(host: HTMLElement): Promise<void> {
    this.host = host;
    host.innerHTML = `
      ${sectionHead("One inbox", "Every channel,", "one conversation list.",
        "Website chat, WhatsApp, Instagram, Facebook, SMS and email arrive here. The AI answers; staff can take over any thread.")}
      <div class="inbox-grid">
        <div class="card inbox-list">
          <div class="filters" id="ibFilters">${["all", "whatsapp", "instagram", "facebook", "email", "web", "sms"].map((f) =>
            `<button data-f="${f}" class="${f === "all" ? "on" : ""}" title="${f}">${f === "all" ? "All" : channelIcon(f)}</button>`).join("")}</div>
          <div class="ib-rows" id="ibRows"></div>
        </div>
        <div class="phone-col" id="ibPhone"></div>
        <div class="ib-side">
          <div class="card" id="ibContact"><div class="eyebrow">Conversation</div><p class="muted">Pick a conversation, or send a sample message below.</p></div>
          <div class="card"><div class="eyebrow">New message arrives</div>
            <div class="samples">${SAMPLES.map((s, i) => `<button class="sample" data-i="${i}"><span class="ch-dot ${s.channel}">${channelIcon(s.channel)}</span>
              <span><b>${esc(s.text)}</b><small>${channelLabel[s.channel]} · ${esc(s.name)}</small></span></button>`).join("")}</div></div>
        </div>
      </div>`;
    this.phone = new Phone(host.querySelector("#ibPhone") as HTMLElement, {
      clinicId: state.clinic.id, clinicName: state.clinic.name, label: "Shown on the patient's own app",
    });
    this.phone.clear("Select a conversation");
    host.querySelectorAll<HTMLButtonElement>("#ibFilters button").forEach((b) => b.onclick = () => {
      host.querySelectorAll("#ibFilters button").forEach((x) => x.classList.remove("on"));
      b.classList.add("on"); this.filter = b.dataset.f!; this.renderRows();
    });
    host.querySelectorAll<HTMLButtonElement>(".sample").forEach((b) => b.onclick = () => this.sample(SAMPLES[+b.dataset.i!]));
    this.off = onLive((item) => {
      if (["message", "inbound", "handoff"].includes(item.kind)) {
        if (this.refreshTimer) clearTimeout(this.refreshTimer);
        this.refreshTimer = window.setTimeout(() => this.load(), 500);
      }
    });
    await this.load();
  }

  private async load(): Promise<void> {
    this.rows = await api.inbox(state.clinic.id);
    this.renderRows();
    if (this.selected) this.renderContact();
  }

  private renderRows(): void {
    const box = this.host.querySelector("#ibRows") as HTMLElement;
    const rows = this.rows.filter((r) => this.filter === "all" || r.channel === this.filter);
    box.innerHTML = rows.length ? rows.map((r) => `
      <div class="ib-row ${r.id === this.selected ? "sel" : ""}" data-id="${r.id}">
        <span class="ch-dot ${r.channel}">${channelIcon(r.channel)}</span>
        <div class="ib-txt"><div class="ib-top"><b>${esc(r.contact_name)}</b><time>${esc(r.updated_at.slice(11, 16))}</time></div>
          <div class="ib-last">${r.last_direction === "out" ? "<span class='ai-tag'>AI</span>" : ""}${esc(r.last_message ?? "")}</div></div>
        ${r.handled_by === "staff" ? `<span class="badge red">Staff</span>` : ""}${r.pending ? `<span class="badge gold">${r.pending}</span>` : ""}
      </div>`).join("") : `<div class="muted pad">No conversations yet. Use “New message arrives” →</div>`;
    box.querySelectorAll<HTMLElement>(".ib-row").forEach((row) => row.onclick = () => this.select(+row.dataset.id!));
  }

  private async select(id: number): Promise<void> {
    this.selected = id;
    this.renderRows();
    await this.phone!.open(id);
    this.renderContact();
  }

  private async renderContact(): Promise<void> {
    if (!this.selected) return;
    const conv = await api.conversation(this.selected);
    const pending = conv.messages.filter((m) => m.status !== "sent");
    const box = this.host.querySelector("#ibContact") as HTMLElement;
    box.innerHTML = `
      <div class="eyebrow">Conversation</div>
      <div class="contact-head"><span class="ch-dot ${conv.channel} lg">${channelIcon(conv.channel)}</span>
        <div><b>${esc(conv.contact_name)}</b><small>${channelLabel[conv.channel]} · ${conv.patient_id ? "patient" : conv.lead_id ? "ad lead" : "new contact"}</small></div></div>
      <div class="handler ${conv.handled_by}">${conv.handled_by === "staff" ? `${icons.user} Staff is handling this - AI is paused` : `${icons.sparkle} AI agents are handling this`}</div>
      <button class="btn ${conv.handled_by === "staff" ? "gold" : "outline"} wide" id="ibToggle">
        ${conv.handled_by === "staff" ? "Hand back to AI" : "Take over as staff"}</button>
      ${conv.handled_by === "staff" ? `<form class="staff-reply" id="ibStaff"><input placeholder="Reply as staff…"><button class="btn navy">Send</button></form>` : ""}
      ${pending.length ? `<div class="eyebrow mt">Waiting</div>${pending.map((m) => `<div class="pending-msg"><small>${esc(m.sender)} · ${m.status === "scheduled" ? `scheduled ${esc(m.scheduled_for)}` : "needs approval"}</small>
        <p>${esc(m.body)}</p>${m.status === "pending_approval" ? `<button class="btn navy sm" data-ap="${m.id}">Approve &amp; send</button>` : ""}</div>`).join("")}` : ""}`;
    (box.querySelector("#ibToggle") as HTMLButtonElement).onclick = async () => {
      if (conv.handled_by === "staff") await api.release(conv.id); else await api.takeover(conv.id);
      await this.load();
    };
    const staffForm = box.querySelector("#ibStaff") as HTMLFormElement | null;
    if (staffForm) staffForm.onsubmit = async (e) => {
      e.preventDefault();
      const input = staffForm.querySelector("input") as HTMLInputElement;
      if (!input.value.trim()) return;
      await api.staffReply(conv.id, input.value.trim()); input.value = "";
    };
    box.querySelectorAll<HTMLButtonElement>("[data-ap]").forEach((b) => b.onclick = async () => {
      await api.approve(+b.dataset.ap!); toast("Approved and sent"); this.renderContact();
    });
  }

  private async sample(s: { channel: Channel; name: string; text: string }): Promise<void> {
    try {
      this.phone!.setChannel(s.channel);
      this.phone!.clear("");
      this.phone!.conversationId = null;
      await this.phone!.autoType(s.text, s.name);
      this.selected = this.phone!.conversationId;
      await this.load();
    } catch (e: any) { toast(e.message, "err"); }
  }

  unmount(): void { this.phone?.destroy(); this.off?.(); if (this.refreshTimer) clearTimeout(this.refreshTimer); }
}

