/**
 * Everything a licence needs, with no dependence on the screen: opening a customer's request
 * code, signing a licence, and the key vault's cryptography. It mirrors engine/fr_engine/license.py
 * exactly - test/interop.ts proves the engine accepts what this file makes.
 */
import { gcm } from "@noble/ciphers/aes";
import { chacha20poly1305 } from "@noble/ciphers/chacha";
import { ed25519, x25519 } from "@noble/curves/ed25519";
import { hkdf } from "@noble/hashes/hkdf";
import { scryptAsync } from "@noble/hashes/scrypt";
import { sha256 } from "@noble/hashes/sha256";
import { PUBLIC_KEYS, SEED_HEX } from "./constants.gen";

export const PARTS = ["uuid", "board", "system", "cpu", "gpu", "ram", "disk", "model"] as const;
export const MISSING = "00000000";
export type Term = "1m" | "6m" | "1y" | "lifetime" | "date";
export interface Request { fp: string[]; vm: boolean; host: string; created: string }
export interface Payload {
  v: 2; id: string; customer: string; fp: string[]; host: string; issued: string; expires: string | null;
  mode: "any" | "hotel" | "market" | "bank"; cameras: number; vm: boolean; mk: string;
}
export class LicenceError extends Error {
  constructor(public code: string) { super(code); }
}

const enc = new TextEncoder();
const dec = new TextDecoder();
export const hex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
export const unhex = (s: string) => new Uint8Array((s.match(/../g) ?? []).map((x) => parseInt(x, 16)));
const concat = (...parts: Uint8Array[]) => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
};
export function random(n: number): Uint8Array {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b;
}
export function b64(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}
export function unb64(s: string): Uint8Array {
  return Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
}
const b64url = (b: Uint8Array) => b64(b).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
function unbase32(text: string): Uint8Array {
  const out: number[] = [];
  let bits = 0, value = 0;
  for (const ch of text) {
    const v = B32.indexOf(ch);
    if (v < 0) throw new LicenceError("bad_request_code");
    value = (value << 5) | v;
    bits += 5;
    if (bits >= 8) { bits -= 8; out.push((value >>> bits) & 0xff); }
  }
  return new Uint8Array(out);
}

// ------------------------------------------------------------------ the vendor's key
const PKCS8_ED25519 = "302e020100300506032b657004220420";

/** The 32 secret bytes inside license_private.pem. */
export function parseKey(pem: string): Uint8Array {
  const body = pem.replace(/-----[A-Z ]+-----/g, "").replace(/\s+/g, "");
  let der: Uint8Array;
  try { der = unb64(body); } catch { throw new LicenceError("bad_key"); }
  if (der.length !== 48 || hex(der.slice(0, 16)) !== PKCS8_ED25519) throw new LicenceError("bad_key");
  const seed = der.slice(16);
  if (!PUBLIC_KEYS.includes(hex(ed25519.getPublicKey(seed)))) throw new LicenceError("foreign_key");
  return seed;
}
const derive = (seed: Uint8Array, purpose: string) => hkdf(sha256, seed, undefined, enc.encode(purpose), 32);

// ------------------------------------------------------------------ the customer's request code
/** Open a request code: only the vendor's key can. */
export function openRequest(code: string, seed: Uint8Array): Request {
  const text = code.toUpperCase().replace("FRQ2", "").replace(/[^A-Z2-7]/g, "");
  try {
    const raw = unbase32(text);
    const mine = derive(seed, "fr-request-key-v1");
    const vendor = x25519.getPublicKey(mine);
    const eph = raw.slice(0, 32);
    const key = hkdf(sha256, x25519.getSharedSecret(mine, eph), concat(eph, vendor), enc.encode("fr-request-v2"), 32);
    const body = chacha20poly1305(key, new Uint8Array(12), enc.encode("FRQ2")).decrypt(raw.slice(32));
    if (body[0] !== 2 || body.length < 38) throw new Error("version");
    const minutes = new DataView(body.buffer, body.byteOffset).getUint32(2);
    return {
      fp: PARTS.map((_, i) => hex(body.slice(6 + 4 * i, 10 + 4 * i))),
      vm: (body[1] & 1) === 1,
      created: new Date(minutes * 60000).toISOString(),
      host: dec.decode(body.slice(38)),
    };
  } catch {
    throw new LicenceError("bad_request_code");
  }
}

// ------------------------------------------------------------------ dates
const pad = (n: number) => String(n).padStart(2, "0");
export const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export function addMonths(day: Date, months: number): Date {
  const total = day.getMonth() + months;
  const y = day.getFullYear() + Math.floor(total / 12), m = ((total % 12) + 12) % 12;
  const last = new Date(y, m + 1, 0).getDate();
  return new Date(y, m, Math.min(day.getDate(), last));
}
export function endDate(term: Term, custom: string, today = new Date()): string | null {
  if (term === "lifetime") return null;
  if (term === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(custom) || custom < isoDate(today)) throw new LicenceError("bad_date");
    return custom;
  }
  return isoDate(addMonths(today, { "1m": 1, "6m": 6, "1y": 12 }[term]));
}

// ------------------------------------------------------------------ the licence
function wrapModelKey(seed: Uint8Array, id: string, fp: string[]): string {
  const master = derive(seed, "fr-model-key-v1");
  const wrapKey = sha256(concat(unhex(SEED_HEX), enc.encode(`|models|${id}|${fp.join("")}`)));
  const nonce = random(12);
  return b64(concat(nonce, gcm(wrapKey, nonce, enc.encode("FRMK")).encrypt(master)));
}

export interface Options { customer: string; term: Term; date: string; mode: "any" | "hotel" | "market" | "bank"; cameras: number; allowVm: boolean }

/** Sign a licence for the computer a request code came from. */
export function issue(seed: Uint8Array, req: Request, o: Options, today = new Date()): { token: string; payload: Payload } {
  const customer = o.customer.trim().slice(0, 120);
  if (!customer) throw new LicenceError("no_customer");
  if (req.vm && !o.allowVm) throw new LicenceError("vm");
  const id = hex(random(4));
  // Keys in alphabetical order, as the engine's own tool writes them.
  const payload: Payload = {
    cameras: Math.max(0, Math.floor(o.cameras) || 0), customer, expires: endDate(o.term, o.date, today), fp: req.fp,
    host: req.host, id, issued: isoDate(today), mk: wrapModelKey(seed, id, req.fp), mode: o.mode, v: 2, vm: req.vm && o.allowVm,
  } as Payload;
  const body = enc.encode(JSON.stringify(payload));
  return { token: `FRL2.${b64url(body)}.${b64url(ed25519.sign(body, seed))}`, payload };
}

// ------------------------------------------------------------------ the key at rest
export interface Sealed { salt: string; nonce: string; data: string }

/** The key never lies on the device in the clear: it is encrypted with a key stretched from the PIN (scrypt). */
export async function seal(seed: Uint8Array, pin: string): Promise<Sealed> {
  const salt = random(16), nonce = random(12);
  const key = await scryptAsync(enc.encode(pin), salt, { N: 2 ** 15, r: 8, p: 1, dkLen: 32 });
  return { salt: b64(salt), nonce: b64(nonce), data: b64(gcm(key, nonce, enc.encode("FRKEY")).encrypt(seed)) };
}
export async function unseal(box: Sealed, pin: string): Promise<Uint8Array> {
  const key = await scryptAsync(enc.encode(pin), unb64(box.salt), { N: 2 ** 15, r: 8, p: 1, dkLen: 32 });
  try { return gcm(key, unb64(box.nonce), enc.encode("FRKEY")).decrypt(unb64(box.data)); } catch { throw new LicenceError("wrong_pin"); }
}
