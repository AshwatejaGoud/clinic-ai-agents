// App shell: header, tabs and the full-width stage where the agents work.
import { api, esc, toast } from "./api.js";
import { icons } from "./icons.js";
import { connect } from "./live.js";
import { state, View } from "./state.js";
import { AgentsView } from "./views/agents.js";
import { DayView } from "./views/day.js";
import { InboxView } from "./views/inbox.js";
import { LeadView } from "./views/lead.js";
import { MapView } from "./views/map.js";
import { MomentsView } from "./views/moments.js";
import { OwnerView } from "./views/owner.js";

const TABS: { key: string; label: string; icon: string; make: () => View }[] = [
  { key: "lead", label: "Speed-to-lead", icon: "bolt", make: () => new LeadView() },
  { key: "moments", label: "Real moments", icon: "chat", make: () => new MomentsView() },
  { key: "inbox", label: "One inbox", icon: "inbox", make: () => new InboxView() },
  { key: "map", label: "Clinic map", icon: "brain", make: () => new MapView() },
  { key: "agents", label: "Agents", icon: "sparkle", make: () => new AgentsView(go) },
  { key: "day", label: "A day", icon: "sunrise", make: () => new DayView() },
  { key: "owner", label: "Owner view", icon: "clipboard", make: () => new OwnerView() },
];

let current: View | null = null;

async function go(key: string): Promise<void> {
  const tab = TABS.find((t) => t.key === key) ?? TABS[0];
  current?.unmount?.();
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", (b as HTMLElement).dataset.k === tab.key));
  const stage = document.getElementById("stage")!;
  stage.innerHTML = "";
  stage.scrollTop = 0;
  if (location.hash !== `#${tab.key}`) history.replaceState(null, "", `#${tab.key}`);
  current = tab.make();
  try { await current.mount(stage); } catch (e: any) { stage.innerHTML = `<div class="card">${esc(e.message)}</div>`; }
}

async function boot(): Promise<void> {
  const [health, clinics] = await Promise.all([api.health(), api.clinics()]);
  state.clinics = clinics;
  state.clinic = clinics.find((c) => c.id === localStorage.getItem("clinic")) ?? clinics[0];
  state.mode = health.mode;
  const modeText = health.mode === "mock"
    ? `Offline AI mode · NLP + rules${health.fallback_reason ? " (Gemini unavailable)" : ""}`
    : `Gemini · ${health.model}`;

  document.getElementById("app")!.innerHTML = `
    <header class="topbar">
      <div class="brand"><span class="logo">${icons.tooth}</span><div><b>ASVIAN</b><small>Clinic AI Team</small></div></div>
      <nav class="tabs">${TABS.map((t) => `<button data-k="${t.key}">${icons[t.icon]}<span>${t.label}</span></button>`).join("")}</nav>
      <div class="top-right">
        <select id="clinicSel" aria-label="Clinic">${clinics.map((c) => `<option value="${c.id}" ${c.id === state.clinic.id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
        <span class="mode ${health.mode}" title="${esc(modeText)}">${health.mode === "mock" ? "Offline AI" : "Gemini"}</span>
        <button class="icon-btn" id="resetBtn" title="Reset demo data">${icons.reset}</button>
      </div>
    </header>
    <div class="shell">
      <main class="stage" id="stage"></main>
    </div>`;

  connect(state.clinic.id, (ok) => document.querySelector(".mode")?.classList.toggle("offline", !ok));
  document.querySelectorAll<HTMLButtonElement>(".tabs button").forEach((b) => b.onclick = () => go(b.dataset.k!));
  (document.getElementById("clinicSel") as HTMLSelectElement).onchange = (e) => {
    state.clinic = clinics.find((c) => c.id === (e.target as HTMLSelectElement).value)!;
    localStorage.setItem("clinic", state.clinic.id);
    connect(state.clinic.id);
    go(location.hash.slice(1) || "lead");
  };
  (document.getElementById("resetBtn") as HTMLButtonElement).onclick = async () => {
    if (!confirmReset()) return;
    await api.reset();
    toast("Demo data reset: fresh bookings, waitlist and patients due");
    go(location.hash.slice(1) || "lead");
  };
  await go(location.hash.slice(1) || "lead");
}

function confirmReset(): boolean {
  return window.confirm("Reset all demo data (bookings, conversations, leads)?");
}

boot().catch((e) => {
  document.getElementById("app")!.innerHTML = `<div class="boot-err">Could not start: ${esc(e.message)}</div>`;
});
