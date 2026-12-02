// A live AI phone call: the agent speaks (browser text-to-speech), the patient answers by
// voice (browser speech recognition) or by tapping / typing. Every turn goes through the same
// agents as chat (Speed-to-lead opens, Front Desk handles the rest).
import { api, el, esc, sleep } from "./api.js";
import { icons } from "./icons.js";
import { onLive } from "./live.js";
export class CallScreen {
    constructor(host, clinicId, clinicName) {
        this.clinicId = clinicId;
        this.clinicName = clinicName;
        this.conversationId = null;
        this.seen = new Set();
        this.started = 0;
        this.tick = null;
        this.queue = Promise.resolve();
        this.recognizer = null;
        this.listening = false;
        this.voiceOn = true;
        this.root = el("div", "call-wrap");
        host.appendChild(this.root);
        this.idle();
        this.off = onLive((item) => this.onLive(item));
    }
    destroy() { this.off(); this.stopAll(); this.root.remove(); }
    idle(note = "Waiting for an enquiry…") {
        this.stopAll();
        this.root.innerHTML = `
      <div class="call-phone idle">
        <div class="call-top"><span>${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase()}</span><span>ASVIAN</span></div>
        <div class="call-center"><div class="call-avatar">${icons.phone}</div><div class="call-sub">${esc(note)}</div></div>
      </div>`;
    }
    /** Start the call for a lead conversation that Speed-to-lead just opened. */
    async start(conversationId, contactName) {
        this.stopAll();
        this.conversationId = conversationId;
        this.seen.clear();
        this.root.innerHTML = `
      <div class="call-phone">
        <div class="call-top"><span id="callClock"></span><span>ASVIAN</span></div>
        <div class="call-center">
          <div class="call-avatar ring">${icons.phone}</div>
          <div class="call-sub" id="callState">Calling ${esc(contactName)}…</div>
          <div class="call-name">${esc(contactName)}</div>
          <div class="call-timer" id="callTimer">00:00</div>
          <div class="wave" id="wave">${Array.from({ length: 22 }, () => "<i></i>").join("")}</div>
        </div>
        <div class="transcript" id="transcript"></div>
        <div class="call-quick" id="callQuick"></div>
        <div class="call-controls">
          <button class="cbtn" id="callMute" title="Agent voice on/off">${icons.sparkle}<small>Voice</small></button>
          <button class="cbtn mic" id="callMic" title="Speak as the patient">${icons.mic}<small>Talk</small></button>
          <button class="cbtn end" id="callEnd" title="End call">${icons.phone}<small>End</small></button>
        </div>
        <form class="call-type" id="callType"><input placeholder="…or type what the patient says"><button>${icons.send}</button></form>
      </div>`;
        this.transcript = this.root.querySelector("#transcript");
        this.stateEl = this.root.querySelector("#callState");
        this.wave = this.root.querySelector("#wave");
        this.timerEl = this.root.querySelector("#callTimer");
        this.quick = this.root.querySelector("#callQuick");
        this.root.querySelector("#callClock").textContent =
            new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase();
        this.root.querySelector("#callEnd").onclick = () => this.end();
        const mute = this.root.querySelector("#callMute");
        mute.classList.toggle("on", this.voiceOn);
        mute.onclick = () => { this.voiceOn = !this.voiceOn; mute.classList.toggle("on", this.voiceOn); if (!this.voiceOn)
            speechSynthesis.cancel(); };
        const mic = this.root.querySelector("#callMic");
        if (!this.speechSupported()) {
            mic.classList.add("disabled");
            mic.title = "Voice input needs Chrome or Safari";
        }
        mic.onclick = () => this.listen();
        const form = this.root.querySelector("#callType");
        form.onsubmit = (e) => {
            e.preventDefault();
            const input = form.querySelector("input");
            if (input.value.trim()) {
                this.say(input.value.trim());
                input.value = "";
            }
        };
        await sleep(1300); // ringing
        this.stateEl.textContent = "Answered by ASVIAN AI";
        this.root.querySelector(".call-avatar")?.classList.remove("ring");
        this.started = Date.now();
        this.tick = window.setInterval(() => {
            const s = Math.floor((Date.now() - this.started) / 1000);
            this.timerEl.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
        }, 500);
        // play the opening line(s) the Speed-to-lead agent already sent
        const conv = await api.conversation(conversationId);
        for (const m of conv.messages.filter((x) => x.status === "sent")) {
            this.seen.add(m.id);
            if (m.direction === "out")
                this.enqueueAi(m.body, m.meta?.offered);
            else
                this.addLine({ who: "patient", text: m.body });
        }
    }
    async say(text) {
        if (!this.conversationId)
            return;
        this.quick.innerHTML = "";
        speechSynthesis.cancel();
        await api.inbound(this.clinicId, text, this.conversationId, undefined, "voice");
    }
    end(note = "Call ended") {
        if (this.tick)
            clearInterval(this.tick);
        this.stopAll();
        if (this.stateEl)
            this.stateEl.textContent = note;
        this.root.querySelector(".call-phone")?.classList.add("ended");
        this.conversationId = null;
    }
    // ---------- live ----------
    onLive(item) {
        if (!this.conversationId || item.conversation_id !== this.conversationId)
            return;
        if (item.kind === "inbound" && !this.seen.has(item.message_id)) {
            this.seen.add(item.message_id);
            this.addLine({ who: "patient", text: item.text });
            this.stateEl.textContent = "ASVIAN is thinking…";
        }
        else if (item.kind === "message" && item.status === "sent" && !this.seen.has(item.message_id)) {
            this.seen.add(item.message_id);
            this.enqueueAi(item.body, item.meta?.offered);
        }
        else if (item.kind === "tool" && item.tool === "book_slot" && !item.result?.error) {
            this.onBooked?.(item.result.start_time);
        }
    }
    enqueueAi(text, offered) {
        this.queue = this.queue.then(async () => {
            if (offered?.length)
                this.onOffered?.(offered.map((o) => o.start_time));
            const line = this.addLine({ who: "ai", text: "" });
            this.stateEl.textContent = "ASVIAN is speaking";
            this.wave.classList.add("on");
            const speaking = this.speak(text);
            for (const w of text.split(" ")) {
                line.querySelector("span").textContent += (line.querySelector("span").textContent ? " " : "") + w;
                this.scroll();
                await sleep(55);
            }
            await speaking;
            this.wave.classList.remove("on");
            this.stateEl.textContent = "Listening…";
            this.renderQuick(offered);
            if (/goodbye/i.test(text))
                setTimeout(() => this.end("Call ended · booked"), 1200);
        }).catch(() => undefined);
    }
    addLine(l) {
        const row = el("div", `tline ${l.who}`, `<b>${l.who === "ai" ? "ASVIAN" : "Patient"}:</b> <span>${esc(l.text)}</span>`);
        this.transcript.appendChild(row);
        this.scroll();
        return row;
    }
    renderQuick(offered) {
        const opts = offered?.length ? offered.map((o) => o.label.replace(/^./, (c) => c.toUpperCase()))
            : ["Yes please", "No thanks, that's all"];
        this.quick.innerHTML = "";
        opts.concat(offered?.length ? ["Do you have anything later?"] : []).forEach((t) => {
            const b = el("button", "chip dark", esc(t));
            b.onclick = () => this.say(t);
            this.quick.appendChild(b);
        });
    }
    scroll() { this.transcript.scrollTop = this.transcript.scrollHeight; }
    // ---------- voice ----------
    speak(text) {
        if (!this.voiceOn || !("speechSynthesis" in window))
            return sleep(Math.min(4000, 400 + text.length * 35)).then(() => undefined);
        return new Promise((resolve) => {
            const u = new SpeechSynthesisUtterance(text.replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, ""));
            const voices = speechSynthesis.getVoices();
            u.voice = voices.find((v) => /en-IN/i.test(v.lang)) ?? voices.find((v) => /Samantha|Google UK English Female|Karen|Serena/i.test(v.name))
                ?? voices.find((v) => v.lang.startsWith("en")) ?? null;
            u.rate = 1.02;
            u.onend = () => resolve();
            u.onerror = () => resolve();
            speechSynthesis.speak(u);
            setTimeout(resolve, 12000); // safety net
        });
    }
    speechSupported() {
        return !!(window.webkitSpeechRecognition || window.SpeechRecognition);
    }
    listen() {
        if (!this.speechSupported() || !this.conversationId)
            return;
        if (this.listening) {
            this.recognizer?.stop();
            return;
        }
        const SR = window.webkitSpeechRecognition || window.SpeechRecognition;
        this.recognizer = new SR();
        this.recognizer.lang = "en-IN";
        this.recognizer.interimResults = false;
        this.recognizer.maxAlternatives = 1;
        const mic = this.root.querySelector("#callMic");
        speechSynthesis.cancel();
        this.listening = true;
        mic.classList.add("live");
        this.stateEl.textContent = "Listening to you… speak now";
        this.recognizer.onresult = (e) => { const text = e.results[0][0].transcript; if (text)
            this.say(text); };
        this.recognizer.onend = () => { this.listening = false; mic.classList.remove("live"); };
        this.recognizer.onerror = () => { this.listening = false; mic.classList.remove("live"); this.stateEl.textContent = "Mic not available - tap an option or type"; };
        this.recognizer.start();
    }
    stopAll() {
        if (this.tick)
            clearInterval(this.tick);
        try {
            speechSynthesis.cancel();
        }
        catch { /* ignore */ }
        try {
            this.recognizer?.stop();
        }
        catch { /* ignore */ }
    }
}
