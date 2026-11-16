/** What the app keeps on the device: the vendor key (encrypted with the PIN), the licences made, the preferences. */
import { seal, unseal, type Payload, type Sealed } from "./core";

const get = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const set = (k: string, v: string | null) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* storage unavailable */ } };
export const pref = { get, set };

export interface Issued extends Omit<Payload, "mk" | "fp" | "v"> { token: string; at: string }

export const hasKey = () => get("fr.lic.key") !== null;
export async function saveKey(seed: Uint8Array, pin: string): Promise<void> {
  set("fr.lic.key", JSON.stringify(await seal(seed, pin)));
}
export async function openKey(pin: string): Promise<Uint8Array> {
  return unseal(JSON.parse(get("fr.lic.key") || "{}") as Sealed, pin);
}
export const forgetKey = () => set("fr.lic.key", null);

export function history(): Issued[] {
  try { return JSON.parse(get("fr.lic.history") || "[]") as Issued[]; } catch { return []; }
}
export function remember(item: Issued): Issued[] {
  const all = [item, ...history()].slice(0, 2000);
  set("fr.lic.history", JSON.stringify(all));
  return all;
}
export function forget(id: string): Issued[] {
  const all = history().filter((x) => x.id !== id);
  set("fr.lic.history", JSON.stringify(all));
  return all;
}
export function toCsv(items: Issued[]): string {
  const cell = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const rows = items.map((x) => [x.id, x.issued, x.expires ?? "lifetime", x.customer, x.mode, x.cameras, x.host, x.vm ? "yes" : "no"].map(cell).join(","));
  return ["id,issued,expires,customer,site_type,cameras,computer,virtual_machine", ...rows].join("\r\n") + "\r\n";
}
