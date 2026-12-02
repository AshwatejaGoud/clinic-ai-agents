// Typed API client for the FastAPI backend.
async function request(path, init = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
    const data = await res.json().catch(() => ({}));
    if (!res.ok)
        throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail ?? res.statusText));
    return data;
}
const post = (path, body) => request(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const api = {
    health: () => request("/health"),
    clinics: () => request("/clinics"),
    agents: (cid) => request(`/clinics/${cid}/agents`),
    updateAgent: (cid, agent, body, templateKey) => request(`/clinics/${cid}/agents/${agent}${templateKey ? `?template_key=${templateKey}` : ""}`, { method: "PATCH", body: JSON.stringify(body) }),
    inbox: (cid) => request(`/clinics/${cid}/inbox`),
    conversation: (id) => request(`/conversations/${id}`),
    inbound: (cid, text, conversationId, contactName, channel) => post("/inbound", { clinic_id: cid, text, conversation_id: conversationId ?? null,
        contact_name: contactName ?? "Website visitor", channel: channel ?? "web" }),
    lead: (body) => post("/leads", body),
    scenario: (cid, kind) => post(`/scenarios/${kind}?clinic_id=${cid}`),
    simulate: (cid, kind) => post(`/simulate/${kind}?clinic_id=${cid}`),
    runDay: (cid) => post(`/run-day?clinic_id=${cid}`),
    approve: (id) => post(`/messages/${id}/approve`),
    takeover: (id) => post(`/conversations/${id}/takeover`),
    release: (id) => post(`/conversations/${id}/release`),
    staffReply: (id, text) => post(`/conversations/${id}/staff-reply`, { text }),
    staffAsk: (cid, question) => post("/staff/ask", { clinic_id: cid, question }),
    overview: (cid) => request(`/clinics/${cid}/overview`),
    slots: (cid, day) => request(`/clinics/${cid}/slots${day ? `?day=${day}` : ""}`),
    week: (cid) => request(`/clinics/${cid}/week`),
    taskDone: (id) => post(`/tasks/${id}/done`),
    reset: () => post("/reset"),
    nlp: (cid, text) => post("/nlp/analyze", { clinic_id: cid, text }),
};
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const el = (tag, cls = "", html = "") => {
    const node = document.createElement(tag);
    if (cls)
        node.className = cls;
    if (html)
        node.innerHTML = html;
    return node;
};
export function timeNow() {
    return new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase().replace(" ", "");
}
export function toast(text, kind = "ok") {
    const t = el("div", `toast ${kind}`, esc(text));
    document.body.appendChild(t);
    setTimeout(() => t.classList.add("show"), 10);
    setTimeout(() => { t.classList.remove("show"); setTimeout(() => t.remove(), 300); }, 3200);
}
