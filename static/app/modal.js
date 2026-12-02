import { el, esc } from "./api.js";
/** Small promise-based modal. Resolves with collect() on Save, or null on Cancel. */
export function modal(title, bodyHtml, collect) {
    return new Promise((resolve) => {
        const wrap = el("div", "modal-wrap", `
      <div class="modal" role="dialog" aria-modal="true">
        <h3>${esc(title)}</h3><div class="modal-body">${bodyHtml}</div>
        <div class="modal-actions"><button class="btn outline" data-x="cancel">Cancel</button><button class="btn navy" data-x="save">Save</button></div>
      </div>`);
        document.body.appendChild(wrap);
        const close = (v) => { wrap.remove(); resolve(v); };
        wrap.addEventListener("click", (e) => {
            const t = e.target;
            if (t === wrap || t.dataset.x === "cancel")
                close(null);
            if (t.dataset.x === "save")
                close(collect());
        });
        wrap.querySelector("input, textarea")?.focus();
    });
}
