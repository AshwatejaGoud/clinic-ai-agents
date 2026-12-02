import { Clinic } from "./api.js";

export const state = {
  clinic: null as unknown as Clinic,
  clinics: [] as Clinic[],
  mode: "mock",
};

export interface View {
  title: string;
  mount(host: HTMLElement): void | Promise<void>;
  unmount?(): void;
}

export const sectionHead = (eyebrow: string, title: string, accent: string, sub = "") => `
  <div class="section-head">
    <div class="eyebrow-line"><span></span><b>${eyebrow}</b><span></span></div>
    <h1>${title} <em>${accent}</em></h1>
    ${sub ? `<p>${sub}</p>` : ""}
  </div>`;

export const handleOf = (name: string) => name.toLowerCase().replace(/[^a-z]/g, "");
