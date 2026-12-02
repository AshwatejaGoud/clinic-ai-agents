// The clinic map: the Clinic brain at the centre, every agent around it. Lines light up live.
import { api, esc } from "../api.js";
import { icons } from "../icons.js";
import { onLive } from "../live.js";
import { sectionHead, state } from "../state.js";
export class MapView {
    constructor() {
        this.title = "Clinic map";
        this.agents = [];
        this.off = null;
        this.selected = "front_desk";
    }
    async mount(host) {
        this.host = host;
        this.agents = await api.agents(state.clinic.id);
        host.innerHTML = `
      ${sectionHead("The clinic map", `${["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"][this.agents.length] ?? this.agents.length} agents,`, "one clinic.", "Point at or tap any agent to see what it does. Lines light up live while an agent is working.")}
      <div class="map-grid">
        <div class="map-stage" id="mapStage"><svg class="map-lines" id="mapLines" viewBox="0 0 1000 620" preserveAspectRatio="none"></svg></div>
        <div class="card agent-detail" id="agentDetail"></div>
      </div>`;
        this.draw();
        this.detail(this.selected);
        this.off = onLive((item) => {
            const names = item.kind === "event" ? item.subscribers ?? [] : item.kind === "rag" ? ["knowledge"] : item.agent ? [item.agent] : [];
            names.forEach((n) => this.pulse(n));
        });
    }
    draw() {
        const stage = this.host.querySelector("#mapStage");
        const svg = this.host.querySelector("#mapLines");
        const cx = 500, cy = 310, rx = 400, ry = 245;
        let lines = "";
        stage.querySelectorAll(".map-node, .map-hub").forEach((n) => n.remove());
        this.agents.forEach((a, i) => {
            const ang = (i / this.agents.length) * Math.PI * 2 - Math.PI / 2;
            const x = cx + rx * Math.cos(ang), y = cy + ry * Math.sin(ang);
            const mx = cx + (x - cx) * 0.55, my = cy + (y - cy) * 0.55;
            lines += `<line data-a="${a.name}" x1="${cx}" y1="${cy}" x2="${x}" y2="${y}"/><circle data-a="${a.name}" cx="${mx}" cy="${my}" r="5"/>`;
            const node = document.createElement("button");
            node.className = `map-node ${a.enabled ? "" : "off"} ${a.name === this.selected ? "sel" : ""}`;
            node.dataset.a = a.name;
            node.style.left = `${x / 10}%`;
            node.style.top = `${y / 6.2}%`;
            node.innerHTML = `<span class="mn-ic">${icons[a.icon] ?? icons.sparkle}</span><span>${esc(a.label)}</span>
        <span class="mn-tag ${a.enabled ? "live" : ""}">${a.enabled ? "Live" : "Off"}</span>
        <span class="tip"><b>${esc(a.label)}</b>${esc(a.does)}<small>${esc(a.trigger)}</small></span>`;
            node.onclick = () => { this.selected = a.name; this.draw(); this.detail(a.name); };
            stage.appendChild(node);
        });
        svg.innerHTML = lines;
        const hub = document.createElement("div");
        hub.className = "map-hub";
        hub.innerHTML = `<span class="hub-ic">${icons.brain}</span><b>Clinic brain</b><small>Services · hours · policies · tone</small>
      <small class="hub-sub">${esc(state.clinic.name)}</small>`;
        stage.appendChild(hub);
    }
    pulse(name) {
        const els = this.host.querySelectorAll(`[data-a="${name}"]`);
        els.forEach((e) => { e.classList.remove("pulse"); void e.getBoundingClientRect(); e.classList.add("pulse"); });
    }
    detail(name) {
        const a = this.agents.find((x) => x.name === name);
        const box = this.host.querySelector("#agentDetail");
        if (!a)
            return;
        box.innerHTML = `
      <div class="ad-head"><span class="circle-ic">${icons[a.icon]}</span><div><h3>${esc(a.label)}</h3>
        <span class="mn-tag ${a.enabled ? "live" : ""}">${a.enabled ? "Live" : "Switched off"}</span></div></div>
      <p>${esc(a.does)}</p>
      <div class="bubble-demo">${esc(a.example)}</div>
      <dl class="facts">
        <dt>Triggered by</dt><dd>${esc(a.trigger)}</dd>
        <dt>Listens to</dt><dd>${a.events.length ? a.events.map((e) => `<code>${esc(e)}</code>`).join(" ") : "Direct calls"}</dd>
        <dt>Timing</dt><dd>${esc(a.timing ?? "-")}</dd>
        <dt>Messages sent</dt><dd>${a.messages_sent}</dd>
        <dt>Approval</dt><dd>${a.require_approval ? "Staff approve every message" : "Sends automatically"}</dd>
      </dl>
      <p class="muted small">Every agent reads the same Clinic brain, so a patient gets the same answer whichever agent replies.</p>`;
    }
    unmount() { this.off?.(); }
}
