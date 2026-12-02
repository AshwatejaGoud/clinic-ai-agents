export const state = {
    clinic: null,
    clinics: [],
    mode: "mock",
};
export const sectionHead = (eyebrow, title, accent, sub = "") => `
  <div class="section-head">
    <div class="eyebrow-line"><span></span><b>${eyebrow}</b><span></span></div>
    <h1>${title} <em>${accent}</em></h1>
    ${sub ? `<p>${sub}</p>` : ""}
  </div>`;
export const handleOf = (name) => name.toLowerCase().replace(/[^a-z]/g, "");
