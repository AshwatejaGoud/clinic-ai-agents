// Typed API client for the FastAPI backend.

export type Channel = "whatsapp" | "instagram" | "facebook" | "web" | "email" | "sms" | "voice";

export interface Clinic { id: string; name: string; specialty: string; city: string; services: string[]; }

export interface Offer { option: number; slot_id: number; start_time: string; label: string; doctor: string; }

export interface Message {
  id: number; direction: "in" | "out"; sender: string; body: string;
  status: "sent" | "pending_approval" | "scheduled"; meta: { offered?: Offer[]; awaiting?: string } | null;
  scheduled_for: string | null; created_at: string;
}

export interface Conversation {
  id: number; clinic_id: string; contact_name: string; channel: Channel; handled_by: "ai" | "staff";
  patient_id: number | null; lead_id: number | null; messages: Message[];
}

export interface InboxRow {
  id: number; contact_name: string; channel: Channel; handled_by: string; updated_at: string;
  patient_id: number | null; lead_id: number | null; last_message: string; last_direction: string; pending: number;
}

export interface Agent {
  name: string; label: string; icon: string; trigger: string; does: string; example: string;
  enabled: boolean; require_approval: boolean; timing: string | null; templates: Record<string, string>;
  messages_sent: number; events: string[];
  latest: { body: string; created_at: string; status: string; contact_name: string; channel: string } | null;
}

export interface TraceItem { kind: string; at: string; agent?: string; conversation_id?: number; [k: string]: any; }

export interface Traced<T> { result: T; trace: TraceItem[]; latency_ms: number; }

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? res.statusText));
  return data as T;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  health: () => request<{ mode: string; model: string | null; fallback_reason: string | null }>("/health"),
  clinics: () => request<Clinic[]>("/clinics"),
  agents: (cid: string) => request<Agent[]>(`/clinics/${cid}/agents`),
  updateAgent: (cid: string, agent: string, body: Record<string, unknown>, templateKey?: string) =>
    request<{ ok: boolean }>(`/clinics/${cid}/agents/${agent}${templateKey ? `?template_key=${templateKey}` : ""}`,
      { method: "PATCH", body: JSON.stringify(body) }),
  inbox: (cid: string) => request<InboxRow[]>(`/clinics/${cid}/inbox`),
  conversation: (id: number) => request<Conversation>(`/conversations/${id}`),
  inbound: (cid: string, text: string, conversationId?: number | null, contactName?: string, channel?: Channel) =>
    post<Traced<any>>("/inbound", { clinic_id: cid, text, conversation_id: conversationId ?? null,
      contact_name: contactName ?? "Website visitor", channel: channel ?? "web" }),
  lead: (body: { clinic_id: string; name: string; phone: string; interest: string; source: string; channel: Channel }) =>
    post<Traced<{ lead_id: number; conversation_id: number; response_ms: number }>>("/leads", body),
  scenario: (cid: string, kind: string) => post<Traced<any>>(`/scenarios/${kind}?clinic_id=${cid}`),
  simulate: (cid: string, kind: string) => post<Traced<any>>(`/simulate/${kind}?clinic_id=${cid}`),
  runDay: (cid: string) => post<Array<Traced<any> & { time: string; key: string; title: string }>>(`/run-day?clinic_id=${cid}`),
  approve: (id: number) => post<{ status: string }>(`/messages/${id}/approve`),
  takeover: (id: number) => post(`/conversations/${id}/takeover`),
  release: (id: number) => post(`/conversations/${id}/release`),
  staffReply: (id: number, text: string) => post(`/conversations/${id}/staff-reply`, { text }),
  staffAsk: (cid: string, question: string) => post<Traced<{ answer: string }>>("/staff/ask", { clinic_id: cid, question }),
  overview: (cid: string) => request<any>(`/clinics/${cid}/overview`),
  slots: (cid: string, day?: string) => request<{ day: string; slots: any[] }>(`/clinics/${cid}/slots${day ? `?day=${day}` : ""}`),
  week: (cid: string) => request<{ days: string[]; times: string[]; cells: Record<string, string>; now: string }>(`/clinics/${cid}/week`),
  taskDone: (id: number) => post(`/tasks/${id}/done`),
  reset: () => post("/reset"),
  nlp: (cid: string, text: string) => post<any>("/nlp/analyze", { clinic_id: cid, text }),
};

export const esc = (s: unknown): string =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls = "", html = ""): HTMLElementTagNameMap[K] => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (html) node.innerHTML = html;
  return node;
};

export function timeNow(): string {
  return new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase().replace(" ", "");
}

export function toast(text: string, kind: "ok" | "err" = "ok"): void {
  const t = el("div", `toast ${kind}`, esc(text));
  document.body.appendChild(t);
  setTimeout(() => t.classList.add("show"), 10);
  setTimeout(() => { t.classList.remove("show"); setTimeout(() => t.remove(), 300); }, 3200);
}
