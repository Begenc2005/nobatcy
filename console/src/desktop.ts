/** What only the desktop window can do (see src-tauri/src/main.rs). In a browser every call answers "not available". */
type Internals = { invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T> };
const internals = (): Internals | null => (window as unknown as { __TAURI_INTERNALS__?: Internals }).__TAURI_INTERNALS__ ?? null;

export const isDesktop = () => internals() !== null;

async function call<T>(cmd: string, args?: Record<string, unknown>, fallback?: T): Promise<T> {
  const t = internals();
  if (!t) return fallback as T;
  return t.invoke<T>(cmd, args);
}

export const localEngine = () => call<boolean>("local_engine", undefined, false).catch(() => false);
export const startEngine = () => call<string>("start_engine");
export const portOpen = (host: string, port: number) => call<boolean>("port_open", { host, port }, true).catch(() => true);
export const trustLocalEngine = () => call<void>("trust_local_engine");
export const trustServer = (host: string, port: number) => call<void>("trust_server", { host, port });
export const quit = () => call<void>("quit");

export const LOCAL = "https://127.0.0.1:8750";
export function parseAddress(url: string): { host: string; port: number; https: boolean; loopback: boolean } | null {
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^\[|\]$/g, "");
    const port = Number(u.port) || (u.protocol === "https:" ? 443 : 80);
    return { host, port, https: u.protocol === "https:", loopback: ["127.0.0.1", "localhost", "::1"].includes(host) };
  } catch { return null; }
}
