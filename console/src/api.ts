// Connection to the engine. The console may run on the same PC or on a station elsewhere on the network.

export type Role = "superadmin" | "admin" | "viewer";
export interface User { id: number; username: string; display_name: string; role: Role; active: boolean; created_at: string }
export interface Sample { id: number; quality: number; source: string; created_at: string }
export interface Person {
  id: number; full_name: string; category: string; watchlist: boolean; doc_number: string; nationality: string;
  birth_date: string; sex: string; room: string; notes: string; allowed_zones: number[]; valid_until: string | null;
  shift_id: number | null; created_at: string; samples?: Sample[]; sample_count?: number; face_sample_id?: number | null;
}
export interface Camera { id: number; name: string; url: string; enabled: boolean; enrollment: boolean; zone_id: number | null; status: string; fps: number; in_view: number }
export interface Shift { id: number; name: string; start: string; end: string; days: string; grace_min: number; break_min: number }
export interface AttTotals {
  worked: number; expected: number; missing: number; overtime: number; late_days: number; late_min: number; early_days: number;
  absent_days: number; leave_days: number; incomplete_days: number; present_days: number;
}
export interface AttPerson extends AttTotals { person_id: number; name: string; category: string; shift_id: number | null; shift: string }
export interface AttDay {
  day: string; weekday: number; scheduled: boolean; first: string; last: string; last_next_day: boolean; status: string; manual: boolean;
  note: string; worked: number; expected: number; missing: number; overtime: number; late: number; early: number; absent: boolean;
  incomplete: boolean; pending: boolean; before_start: boolean;
}
export interface Zone { id: number; name: string; restricted: boolean; dwell_limit_s: number; kind: string }
export interface LicenseInfo {
  state: "valid" | "none" | "expired" | "wrong_machine" | "clock" | "invalid" | "wrong_mode" | "vm"; virtual?: boolean;
  machine_code: string; id: string; customer: string; issued: string; expires: string | null; days_left: number | null;
  mode: string; cameras: number; warn: boolean;
}
/** What a passport reader, a watched folder or a picture of a passport delivered. */
export interface PassportRead {
  id?: number; source?: string; ok: boolean; valid: boolean; sharp?: boolean; expired?: boolean; error?: string; face?: boolean; has_image?: boolean;
  full_name?: string; doc_number?: string; nationality?: string; birth_date?: string; sex?: string; expiry_date?: string;
}
export interface Ev {
  id: number; ts: string; kind: "recognized" | "unknown" | "alert"; rule: string; camera_id: number | null; camera_name: string;
  zone_name: string; person_id: number | null; person_name: string; score: number; track_id: number; has_snapshot: boolean;
  ack_by: string; category?: string;
}
export interface Track { id: number; box: [number, number, number, number]; state: "analyzing" | "recognized" | "unknown"; person_id: number | null; name: string; category: string; score: number; alerts: string[] }
export interface Stats { in_view: number; recognized_today: number; unknown_today: number; alerts_today: number; enrolled: number; cameras_online: number; cameras_total: number }
export interface Settings {
  site_mode: "hotel" | "market" | "bank"; profile: string;
  detection: { person_conf: number; track_low_conf: number; track_lost_seconds: number; face_conf: number };
  recognition: {
    quality_min: number; enroll_quality_min: number; min_good_frames: number; accept_similarity: number; margin: number;
    unknown_frames: number; unknown_similarity: number; recheck_seconds: number; fusion_lvface: number;
    event_cooldown_seconds: number; liveness_on_enroll: boolean; liveness_min: number; lookalike_similarity: number;
  };
  rules: { alert_unknown_everywhere: boolean; alert_sound: boolean; unidentified_alert_seconds?: number };
  storage: { retention_days: number };
  market: { exit_rule: boolean; visit_minutes: number; gesture: boolean; gesture_sensitivity: string };
  passport: { serial_port: string; serial_baud: number; watch_folder: string };
}
export interface Attempt { provider: string; ok: boolean; detail: string }
export interface ModelInfo { file: string | null; provider: string; report: Attempt[] }
export interface EngineInfo {
  version: string; profile: string; active_profile: string; ready: boolean; error: string;
  hardware: { cpu: string; cores: number; gpu_name: string; gpu_vendor: string; vram_mb: number; providers: string[] };
  state: "loading" | "ready" | "error";
  models: { person: ModelInfo; face: ModelInfo; recognizers: (ModelInfo & { tag: string })[]; liveness: boolean; flip_tta: boolean };
  nvidia_runtime: { dir: string; loaded: string[]; failed: Record<string, string> };
  provider_tests: Attempt[];
  reembed: { running: boolean; done: number; total: number };
  cameras: { id: number; name: string; status: string; fps: number }[];
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, public detail: Record<string, unknown> = {}) { super(code); }
}

const isTauri = "__TAURI_INTERNALS__" in window;
const store = {
  get: (k: string) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string | null) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* storage may be unavailable */ } },
};

export function defaultServer(): string {
  return isTauri || location.protocol === "file:" ? "https://127.0.0.1:8750" : location.origin;
}
// The engine speaks HTTPS. An address remembered from an older version is upgraded once.
if (!store.get("fr.tls")) {
  const old = store.get("fr.server");
  if (old) store.set("fr.server", old.replace(/^http:\/\//i, "https://"));
  store.set("fr.tls", "1");
}
export const getServer = () => (store.get("fr.server") || defaultServer()).replace(/\/+$/, "");
/** An address typed without a scheme means HTTPS. */
export const setServer = (url: string) => {
  const u = url.trim().replace(/\/+$/, "");
  store.set("fr.server", u ? (/^https?:\/\//i.test(u) ? u : `https://${u}`) : null);
};
export const getToken = () => store.get("fr.token") || "";
export const setToken = (t: string | null) => store.set("fr.token", t);
export const pref = store;

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> | undefined) };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let body = init.body;
  if (init.json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(init.json); }
  let res: Response;
  try { res = await fetch(getServer() + path, { ...init, headers, body }); }
  catch { throw new ApiError(0, "network"); }
  if (res.status === 401 && token && path !== "/api/login") {
    // The sign-in expired or the account was disabled: go back to the sign-in screen.
    window.dispatchEvent(new Event("fr-signed-out"));
  }
  if (!res.ok) {
    let detail: unknown = null;
    try { detail = (await res.json()).detail; } catch { /* no body */ }
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const d = detail as Record<string, unknown>;
      throw new ApiError(res.status, String(d.code ?? "error"), d);
    }
    throw new ApiError(res.status, typeof detail === "string" ? detail : res.status === 422 ? "invalid_input" : "error");
  }
  return (res.headers.get("content-type") || "").includes("json") ? res.json() : (res.blob() as Promise<T>);
}

/** Fetch a protected image and return an object URL (images need the bearer token, so <img src> alone will not do). */
export async function imageUrl(path: string): Promise<string> {
  return URL.createObjectURL(await api<Blob>(path));
}

export function socket(path: string, onMessage: (ev: MessageEvent) => void, onState?: (open: boolean) => void): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  let timer = 0;
  const connect = () => {
    ws = new WebSocket(getServer().replace(/^http/, "ws") + path);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => { ws?.send(JSON.stringify({ token: getToken() })); onState?.(true); };
    ws.onmessage = onMessage;
    ws.onclose = (e) => {
      onState?.(false);
      // 4401: the engine ended the stream because the sign-in is no longer valid.
      if (e.code === 4401 && !closed) { closed = true; window.dispatchEvent(new Event("fr-signed-out")); return; }
      if (!closed) timer = window.setTimeout(connect, 1500);
    };
  };
  connect();
  return () => { closed = true; clearTimeout(timer); ws?.close(); };
}
