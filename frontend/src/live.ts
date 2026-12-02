// Live stream: Server-Sent Events from /stream -> in-browser pub/sub.
import { TraceItem } from "./api.js";

type Listener = (item: TraceItem) => void;
const listeners = new Set<Listener>();
let source: EventSource | null = null;

export function connect(clinicId: string, onStatus?: (ok: boolean) => void): void {
  source?.close();
  source = new EventSource(`/stream?clinic_id=${encodeURIComponent(clinicId)}`);
  source.onopen = () => onStatus?.(true);
  source.onerror = () => onStatus?.(false);
  source.onmessage = (e) => {
    try {
      const item = JSON.parse(e.data) as TraceItem;
      listeners.forEach((fn) => fn(item));
    } catch { /* ignore malformed */ }
  };
}

export function onLive(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
