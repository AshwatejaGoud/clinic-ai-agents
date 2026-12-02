// A realistic phone that renders a conversation in the patient's own app:
// WhatsApp, Instagram DM, Messenger, SMS, email or the website chat widget.
import { api, Channel, el, esc, Message, Offer, sleep, timeNow } from "./api.js";
import { icons } from "./icons.js";
import { onLive } from "./live.js";

export interface PhoneOptions {
  clinicId: string;
  clinicName: string;
  handle?: string;
  channel?: Channel;
  owner?: boolean;            // the clinic owner's phone (receives alerts from the AI)
  readOnly?: boolean;
  label?: string;             // caption under the phone
  onSent?: (text: string) => void;
}

const AGENT_NAMES: Record<string, string> = {
  front_desk: "Front Desk", speed_to_lead: "Speed-to-lead", recalls: "Recalls", gap_filler: "No-shows",
  reviews: "Reviews", treatment: "Treatment", morning_brief: "Morning brief", staff: "Staff", knowledge: "Knowledge",
};

export class Phone {
  root: HTMLElement;
  private body!: HTMLElement;
  private input!: HTMLInputElement;
  private quick!: HTMLElement;
  private typingEl: HTMLElement | null = null;
  private seen = new Set<number>();
  private queue: Promise<void> = Promise.resolve();
  private unsubscribe: () => void;
  conversationId: number | null = null;
  channel: Channel;
  contactName = "";

  constructor(private host: HTMLElement, private opts: PhoneOptions) {
    this.channel = opts.channel ?? "whatsapp";
    this.root = el("div", "phone-wrap");
    host.appendChild(this.root);
    this.render();
    this.unsubscribe = onLive((item) => this.onLive(item));
  }

  destroy(): void { this.unsubscribe(); if (this.statusTimer) clearTimeout(this.statusTimer); this.root.remove(); }

  setChannel(channel: Channel): void {
    if (channel === this.channel) return;
    this.channel = channel;
    this.render();
  }

  // ---------- rendering ----------
  private render(): void {
    const c = this.channel;
    const name = this.opts.owner ? "ASVIAN · Clinic AI" : this.opts.clinicName;
    const handle = this.opts.handle ?? this.opts.clinicName.toLowerCase().replace(/[^a-z]/g, "");
    const initials = this.opts.owner ? "AI" : this.opts.clinicName.split(" ").map((w) => w[0]).slice(0, 2).join("");
    const headers: Record<string, string> = {
      whatsapp: `<div class="app-head wa"><span class="ic">${icons.back}</span><span class="avatar wa-av">${esc(initials)}</span>
        <div class="who"><b>${esc(name)} <span class="vf">${icons.verified}</span></b><small>${this.opts.owner ? "Private alerts" : "Business account"}</small></div>
        <span class="ic">${icons.phone}</span><span class="ic">${icons.dots}</span></div>`,
      instagram: `<div class="app-head ig"><span class="ic">${icons.back}</span><span class="avatar ig-av"><span>${esc(initials)}</span></span>
        <div class="who"><b>${esc(name)}</b><small>${esc(handle)}</small></div><span class="ic">${icons.phone}</span><span class="ic">${icons.camera}</span></div>`,
      facebook: `<div class="app-head fb"><span class="ic">${icons.back}</span><span class="avatar fb-av">${esc(initials)}</span>
        <div class="who"><b>${esc(name)}</b><small>Typically replies instantly</small></div><span class="ic">${icons.phone}</span></div>`,
      sms: `<div class="app-head sms"><span class="ic back">${icons.back}</span><div class="sms-who"><span class="avatar sms-av">${esc(initials)}</span><b>${esc(name)}</b></div></div>`,
      email: `<div class="app-head mail"><span class="ic">${icons.back}</span><div class="who"><b>Inbox</b><small>${esc(name)}</small></div><span class="ic">${icons.edit}</span></div>`,
      web: `<div class="app-head web"><div class="url">${esc(handle)}.com</div></div>`,
    };
    const composer: Record<string, string> = {
      whatsapp: `<div class="compose wa"><div class="field"><input placeholder="Message"><span class="ic">${icons.camera}</span></div><button class="send wa-send">${icons.send}</button></div>`,
      instagram: `<div class="compose ig"><div class="field"><span class="cam">${icons.camera}</span><input placeholder="Message..."><button class="send ig-send">Send</button></div></div>`,
      facebook: `<div class="compose fb"><span class="ic plus">${icons.plus}</span><div class="field"><input placeholder="Aa"></div><button class="send fb-send">${icons.send}</button></div>`,
      sms: `<div class="compose sms"><span class="ic plus">${icons.plus}</span><div class="field"><input placeholder="Text Message"><button class="send sms-send">↑</button></div></div>`,
      email: `<div class="compose mail"><div class="field"><input placeholder="Reply..."></div><button class="send mail-send">Send</button></div>`,
      web: `<div class="compose web"><div class="field"><input placeholder="Type your message..."></div><button class="send web-send">${icons.send}</button></div>`,
    };
    const webWidgetHead = c === "web"
      ? `<div class="widget-head"><span class="avatar web-av">${esc(initials)}</span><div><b>${esc(name)}</b><small>● Online · replies instantly</small></div></div>` : "";
    this.root.innerHTML = `
      <div class="agent-status idle"><span class="as-dot"></span><span class="as-text">${this.opts.label ?? "Waiting"}</span></div>
      <div class="phone ${c}${this.opts.owner ? " owner" : ""}">
        <div class="status-bar"><span>${timeNow()}</span><span class="notch"></span><span class="sb-icons">●●● ▮</span></div>
        ${headers[c]}
        <div class="app-body ${c}">${webWidgetHead}<div class="msgs"></div><div class="quick"></div></div>
        ${this.opts.readOnly || this.opts.owner ? `<div class="compose ro">Alerts from your AI team arrive here</div>` : composer[c]}
      </div>`;
    this.body = this.root.querySelector(".msgs") as HTMLElement;
    this.quick = this.root.querySelector(".quick") as HTMLElement;
    this.input = this.root.querySelector(".compose input") as HTMLInputElement;
    const send = this.root.querySelector(".send") as HTMLButtonElement | null;
    if (this.input) {
      this.input.addEventListener("keydown", (e) => { if (e.key === "Enter") this.sendFromInput(); });
      send?.addEventListener("click", () => this.sendFromInput());
    }
    this.seen.clear();
  }

  // ---------- data ----------
  async open(conversationId: number, animate = false): Promise<void> {
    this.conversationId = conversationId;
    const conv = await api.conversation(conversationId);
    this.contactName = conv.contact_name;
    this.setChannel(this.opts.owner ? "whatsapp" : conv.channel === "voice" ? "sms" : conv.channel);
    this.body.innerHTML = "";
    this.quick.innerHTML = "";
    this.seen.clear();
    const visible = conv.messages.filter((m) => m.status === "sent");
    if (!visible.length) this.empty();
    for (const m of visible) {
      this.seen.add(m.id);
      if (animate && m.direction === "out") await this.typeThenShow(m);
      else this.append(m);
    }
    this.renderQuick(visible);
  }

  clear(note = ""): void {
    this.conversationId = null;
    this.body.innerHTML = note ? `<div class="sys-note">${esc(note)}</div>` : "";
    this.quick.innerHTML = "";
    this.seen.clear();
  }

  private empty(): void {
    this.body.innerHTML = `<div class="sys-note">${this.channel === "whatsapp" ? "🔒 Messages are end-to-end encrypted." : "Start of conversation"}</div>`;
  }

  // ---------- live updates ----------
  private status(text: string, busy = true): void {
    const box = this.root.querySelector(".agent-status") as HTMLElement | null;
    if (!box) return;
    box.classList.toggle("idle", !busy);
    (box.querySelector(".as-text") as HTMLElement).innerHTML = text;
    if (this.statusTimer) clearTimeout(this.statusTimer);
    if (busy) this.statusTimer = window.setTimeout(() => this.status(this.opts.label ?? "Waiting", false), 4500);
  }
  private statusTimer: number | null = null;

  private onLive(item: any): void {
    if (!this.conversationId || item.conversation_id !== this.conversationId) return;
    const agent = AGENT_NAMES[item.agent] ?? item.agent;
    const what: Record<string, string> = {
      find_open_slots: "checking the live calendar", book_slot: "booking the slot", ask_knowledge: "asking the Knowledge agent (RAG)",
      reschedule_booking: "moving the booking", cancel_my_booking: "cancelling", get_my_booking: "finding the booking",
      join_waitlist: "adding to the waitlist", handoff_to_staff: "handing over to staff",
    };
    if (item.kind === "nlp") this.status(`<b>NLP</b> understood: <em>${esc(item.intent)}</em>${Object.keys(item.entities || {}).length ? " · " + esc(Object.entries(item.entities).map(([k, v]) => `${k} ${v}`).join(", ")) : ""}`);
    else if (item.kind === "agent") this.status(`<b>${esc(agent)} agent</b> is thinking…`);
    else if (item.kind === "tool") this.status(`<b>${esc(agent)}</b> ${esc(what[item.tool] ?? item.tool)} <small>${item.ms} ms</small>`);
    else if (item.kind === "message" && item.status === "sent") this.status(`<b>${esc(agent)} agent</b> is writing a reply…`);
    else if (item.kind === "message") this.status(`<b>${esc(agent)}</b> prepared a message · ${esc(String(item.status).replace("_", " "))}`);
    if (item.kind === "inbound" && item.message_id && !this.seen.has(item.message_id)) {
      this.seen.add(item.message_id);
      this.enqueue(async () => this.append({ id: item.message_id, direction: "in", sender: "patient", body: item.text,
        status: "sent", meta: null, scheduled_for: null, created_at: "" }));
    } else if (["agent", "nlp", "tool"].includes(item.kind)) {
      this.showTyping();
    } else if (item.kind === "message" && item.status === "sent" && item.message_id && !this.seen.has(item.message_id)) {
      this.seen.add(item.message_id);
      const m: Message = { id: item.message_id, direction: "out", sender: item.agent, body: item.body, status: "sent",
        meta: item.meta ?? null, scheduled_for: null, created_at: "" };
      this.enqueue(async () => {
        await this.typeThenShow(m);
        this.renderQuick([m]);
        this.status(`<b>${esc(agent)} agent</b> replied ✓`);
      });
    }
  }

  private enqueue(fn: () => Promise<void>): void { this.queue = this.queue.then(fn).catch(() => undefined); }

  private async typeThenShow(m: Message): Promise<void> {
    this.showTyping();
    await sleep(650 + Math.min(900, m.body.length * 8));
    this.hideTyping();
    this.append(m);
  }

  private showTyping(): void {
    if (this.typingEl) return;
    this.quick.innerHTML = "";
    this.typingEl = el("div", "bubble-row them", `<div class="bubble typing"><i></i><i></i><i></i></div>`);
    this.body.appendChild(this.typingEl);
    this.scroll();
  }

  private hideTyping(): void { this.typingEl?.remove(); this.typingEl = null; }

  private append(m: Message): void {
    this.body.querySelector(".sys-note:only-child")?.remove();
    const mine = m.direction === "in" && !this.opts.owner;     // patient's own message = right side
    const t = m.created_at ? m.created_at.slice(11, 16) : timeNow();
    const ticks = this.channel === "whatsapp" && mine ? `<span class="ticks">✓✓</span>` : "";
    const by = !mine && m.sender && AGENT_NAMES[m.sender] ? `<div class="by-agent">${icons.sparkle}${AGENT_NAMES[m.sender]} agent</div>` : "";
    const row = el("div", `bubble-row ${mine ? "me" : "them"}`);
    if (this.channel === "email") {
      row.innerHTML = `<div class="mail-card ${mine ? "me" : ""}"><div class="mail-from"><b>${mine ? esc(this.contactName || "You") : esc(this.opts.clinicName)}</b><span>${t}</span></div>
        <div class="mail-subj">${mine ? "Enquiry" : "Re: Your enquiry"}</div><div class="mail-text">${linkify(esc(m.body))}</div></div>${by}`;
    } else {
      row.innerHTML = `<div class="bubble">${linkify(esc(m.body))}<span class="meta">${t}${ticks}</span></div>${by}`;
    }
    row.classList.add("pop");
    this.body.appendChild(row);
    this.scroll();
  }

  private renderQuick(msgs: Message[]): void {
    this.quick.innerHTML = "";
    if (this.opts.readOnly || this.opts.owner) return;
    const last = msgs[msgs.length - 1];
    const offered: Offer[] | undefined = last?.direction === "out" ? last.meta?.offered : undefined;
    const awaiting = last?.direction === "out" && last.meta?.awaiting === "rating";
    const choices = offered?.length ? offered.map((o) => o.label.replace(/^./, (c) => c.toUpperCase()))
      : awaiting ? ["5 ⭐ Loved it", "2 - waited 40 minutes past my time"] : [];
    choices.forEach((label) => {
      const b = el("button", `quick-btn ${this.channel}`, esc(label));
      b.onclick = () => this.send(label.replace(" ⭐ Loved it", " - loved it, so gentle!"));
      this.quick.appendChild(b);
    });
  }

  private scroll(): void { const b = this.body.parentElement!; b.scrollTop = b.scrollHeight; }

  // ---------- sending (as the patient) ----------
  private sendFromInput(): void {
    const text = this.input.value.trim();
    if (text) { this.input.value = ""; this.send(text); }
  }

  async send(text: string, contactName?: string): Promise<any> {
    this.quick.innerHTML = "";
    const res = await api.inbound(this.opts.clinicId, text, this.conversationId, contactName ?? "Website visitor", this.channel);
    if (!this.conversationId && res.result?.conversation_id) {
      this.conversationId = res.result.conversation_id;
      await this.open(this.conversationId!, true);
    }
    this.opts.onSent?.(text);
    return res;
  }

  /** Types the text into the input like a person would, then sends it. */
  async autoType(text: string, contactName?: string): Promise<any> {
    if (!this.input) return this.send(text, contactName);
    this.input.value = "";
    this.input.focus({ preventScroll: true });
    for (const ch of text) { this.input.value += ch; await sleep(28 + Math.random() * 30); }
    await sleep(250);
    this.input.value = "";
    return this.send(text, contactName);
  }
}

function linkify(s: string): string {
  return s.replace(/(https?:\/\/[^\s<]+)/g, '<a href="#" onclick="return false">$1</a>').replace(/\n/g, "<br>");
}
