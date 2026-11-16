// The app must use the same public keys and seed as the engine: they are read from the engine's source.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(here, "../../engine/fr_engine/license.py"), "utf8");
const list = (name) => [...src.match(new RegExp(`${name}: tuple\\[str, \\.\\.\\.\\] = \\(([^)]*)\\)`))[1].matchAll(/"([0-9a-f]+)"/g)].map((m) => m[1]);
const seed = src.match(/SEED = bytes\.fromhex\("([0-9a-f]+)"\)/)[1];
const out = `// Generated from engine/fr_engine/license.py by scripts/sync-constants.mjs - do not edit.
export const PUBLIC_KEYS = ${JSON.stringify(list("PUBLIC_KEYS"))};
export const REQUEST_KEYS = ${JSON.stringify(list("REQUEST_KEYS"))};
export const SEED_HEX = "${seed}";
`;
writeFileSync(join(here, "../src/constants.gen.ts"), out);
