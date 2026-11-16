// The engine must accept what the app makes: a request code from the real engine code is opened here,
// a licence is signed here, and the engine installs it and gets the key of the models out of it.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { addMonths, endDate, isoDate, issue, LicenceError, openRequest, parseKey, seal, unseal } from "../src/core";

const dir = mkdtempSync(join(tmpdir(), "fr-lic-"));
const engine = join(import.meta.dirname, "../../engine");
const py = (code: string) => execFileSync("python3", ["-c", code], { cwd: engine, encoding: "utf8" }).trim();
const assert = (ok: unknown, what: string) => { if (!ok) { console.error("FAILED:", what); process.exit(1); } console.log("ok  ", what); };

// A vendor key of the test's own; the engine and the app are told to accept it.
const made = JSON.parse(py(`
import json, sys
sys.path.insert(0, "../tools")
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fr_engine import license as lic
k = Ed25519PrivateKey.generate()
pem = k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode()
pub = k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex()
rq = lic.request_private(k).public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex()
lic.REQUEST_KEYS = (rq,)
fp = lic.fingerprint(["uuid-1", "board-1", "sys", "cpu", "", "ram", "disk", "model"])
print(json.dumps({"pem": pem, "pub": pub, "rq": rq, "fp": fp, "code": lic.request_code(fp, True, "RESEPSIYON-ÖN"), "master": lic.model_master_key(k).hex()}))
`));
const constants = await import("../src/constants.gen");
(constants.PUBLIC_KEYS as string[]).splice(0, 99, made.pub);

const seed = parseKey(made.pem);
const req = openRequest(made.code, seed);
assert(JSON.stringify(req.fp) === JSON.stringify(made.fp) && req.vm && req.host === "RESEPSIYON-ÖN", "the app opens a request code made by the engine");
assert(openRequest(made.code.toLowerCase().replace(/-/g, " "), seed).host === req.host, "lower case and spaces do not matter");
for (const bad of [made.code.slice(0, -5), made.code.slice(0, 30) + (made.code[30] === "B" ? "C" : "B") + made.code.slice(31), "FRQ2-AAAA"]) {
  let refused = false;
  try { openRequest(bad, seed); } catch (e) { refused = e instanceof LicenceError; }
  assert(refused, "a damaged request code is refused");
}
let vmRefused = false;
try { issue(seed, req, { customer: "X", term: "1y", date: "", mode: "any", cameras: 0, allowVm: false }); } catch (e) { vmRefused = (e as LicenceError).code === "vm"; }
assert(vmRefused, "a virtual machine needs explicit consent");

const { token, payload } = issue(seed, req, { customer: "Otel Örnek «Ş»", term: "6m", date: "", mode: "hotel", cameras: 8, allowVm: true });
writeFileSync(join(dir, "l.frlic"), token);
const got = JSON.parse(py(`
import json, sys
from pathlib import Path
from fr_engine import license as lic
from fr_engine.store import Vault
lic.PUBLIC_KEYS = ("${made.pub}",)
d = Path(r"${dir}")
m = lic.LicenseManager(d, Vault(d)); m.fp = ${JSON.stringify(made.fp)}; m.virtual = True
st = m.install(Path(r"${join(dir, "l.frlic")}").read_text(), "hotel")
print(json.dumps({"state": st["state"], "customer": st["customer"], "expires": st["expires"], "cameras": st["cameras"], "mode": st["mode"], "key": m.model_key().hex(), "market": m.check("market")}))
`));
assert(got.state === "valid" && got.customer === "Otel Örnek «Ş»" && got.cameras === 8 && got.mode === "hotel", "the engine installs a licence signed by the app");
assert(got.key === made.master, "the engine gets the key of the models out of that licence");
assert(got.expires === payload.expires && got.expires === isoDate(addMonths(new Date(), 6)), "the term ends on the same day for both");
assert(got.market === "wrong_mode", "the site type in the licence is enforced");
assert(isoDate(addMonths(new Date(2026, 0, 31), 1)) === "2026-02-28" && endDate("lifetime", "") === null, "month ends are handled like the engine's tool");

const box = await seal(seed, "482913");
assert(Buffer.from(await unseal(box, "482913")).equals(Buffer.from(seed)), "the key comes back with the right PIN");
let wrong = false;
try { await unseal(box, "000000"); } catch (e) { wrong = (e as LicenceError).code === "wrong_pin"; }
assert(wrong && !JSON.stringify(box).includes(Buffer.from(seed).toString("base64").slice(0, 16)), "a wrong PIN opens nothing and the stored form does not contain the key");
console.log("all interop checks passed");
