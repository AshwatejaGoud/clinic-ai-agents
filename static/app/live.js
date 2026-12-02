const listeners = new Set();
let source = null;
export function connect(clinicId, onStatus) {
    source?.close();
    source = new EventSource(`/stream?clinic_id=${encodeURIComponent(clinicId)}`);
    source.onopen = () => onStatus?.(true);
    source.onerror = () => onStatus?.(false);
    source.onmessage = (e) => {
        try {
            const item = JSON.parse(e.data);
            listeners.forEach((fn) => fn(item));
        }
        catch { /* ignore malformed */ }
    };
}
export function onLive(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
}
