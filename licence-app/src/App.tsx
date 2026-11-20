import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ed25519 } from "@noble/curves/ed25519";
import { hex, issue, LicenceError, MISSING, openRequest, parseKey, type Request, type Term } from "./core";
import { detectLang, LANGS, makeT, type Lang, type TFn } from "./i18n";
import { copy, isNative, paste, sendOut } from "./platform";
import { forget, forgetKey, hasKey, history, openKey, pref, remember, saveKey, toCsv, type Issued } from "./store";
import { Field, Icon, Seg, Switch } from "./ui";

type Stage = "setup" | "locked" | "open";
const IDLE_MS = 5 * 60 * 1000;
const errText = (t: TFn, e: unknown) =>
  e instanceof LicenceError ? t(`err.${e.code}`) : t("err.other", { m: e instanceof Error ? e.message : String(e) });

export default function App() {
  const [lang, setLang] = useState<Lang>(() => (pref.get("fr.lic.lang") as Lang) || detectLang());
  const t = useMemo(() => makeT(lang), [lang]);
  const [theme, setTheme] = useState(() => pref.get("fr.lic.theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  const [stage, setStage] = useState<Stage>(() => (hasKey() ? "locked" : "setup"));
  const [seed, setSeed] = useState<Uint8Array | null>(null);
  const [toasts, setToasts] = useState<{ id: number; text: string; alert: boolean }[]>([]);
  useEffect(() => { pref.set("fr.lic.lang", lang); document.documentElement.lang = lang; }, [lang]);
  useEffect(() => { document.documentElement.dataset.theme = theme; pref.set("fr.lic.theme", theme); }, [theme]);
  const toast = useCallback((text: string, alert = false) => {
    const id = Date.now() + Math.random();
    setToasts((x) => [...x, { id, text, alert }]);
    setTimeout(() => setToasts((x) => x.filter((y) => y.id !== id)), 3600);
  }, []);
  const lock = useCallback(() => { setSeed(null); setStage(hasKey() ? "locked" : "setup"); }, []);

  // The open key does not stay open: after 5 minutes without use, and on a phone as soon as the app is left.
  useEffect(() => {
    if (stage !== "open") return;
    let last = Date.now();
    const touch = () => { last = Date.now(); };
    const timer = setInterval(() => { if (Date.now() - last > IDLE_MS) lock(); }, 10000);
    const away = () => { if (document.hidden && isNative) lock(); };
    for (const ev of ["pointerdown", "keydown", "wheel"]) window.addEventListener(ev, touch, { passive: true });
    document.addEventListener("visibilitychange", away);
    return () => {
      clearInterval(timer);
      for (const ev of ["pointerdown", "keydown", "wheel"]) window.removeEventListener(ev, touch);
      document.removeEventListener("visibilitychange", away);
    };
  }, [stage, lock]);

  const head = (
    <div className="row" style={{ gap: 10 }}>
      <Seg label={t("lang")} value={lang} onChange={setLang} options={LANGS.map((l) => ({ value: l, label: l.toUpperCase() }))} />
      <button className="btn icon" aria-label={theme === "dark" ? t("theme.light") : t("theme.dark")}
        onClick={() => setTheme(theme === "dark" ? "light" : "dark")}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
      {stage === "open" && <button className="btn icon" aria-label={t("sec.lock")} onClick={lock}><Icon name="lock" /></button>}
    </div>
  );
  return (
    <>
      {stage === "open" && seed ? (
        <Studio t={t} seed={seed} head={head} toast={toast} lock={lock} />
      ) : (
        <div className="auth">
          <div className="glass panel pop">
            <div className="row between wrap" style={{ gap: 12 }}>
              <Brand t={t} />
              {head}
            </div>
            {stage === "setup"
              ? <Setup t={t} onDone={(s) => { setSeed(s); setStage("open"); }} />
              : <Unlock t={t} onOpen={(s) => { setSeed(s); setStage("open"); }} onForget={() => { forgetKey(); setStage("setup"); }} />}
          </div>
        </div>
      )}
      <div className="toasts" aria-live="polite">
        {toasts.map((x) => <div key={x.id} className={`toast glass pop${x.alert ? " alert" : ""}`}>{x.text}</div>)}
      </div>
    </>
  );
}

function Brand({ t }: { t: TFn }) {
  return (
    <div className="brand">
      <span className="brand-mark"><Icon name="key" size={22} /></span>
      <div className="col" style={{ gap: 0 }}><span>{t("app")}</span><span className="tiny mute" style={{ fontWeight: 500 }}>{t("tagline")}</span></div>
    </div>
  );
}

function PinPair({ t, busy, onSubmit, label }: { t: TFn; busy: boolean; onSubmit: (pin: string) => void; label: string }) {
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [err, setErr] = useState("");
  return (
    <form className="col" style={{ gap: 14 }} onSubmit={(e) => {
      e.preventDefault();
      if (a.length < 6) return setErr(t("err.pin_short"));
      if (a !== b) return setErr(t("err.pin_mismatch"));
      setErr("");
      onSubmit(a);
    }}>
      <Field label={t("pin.new")}><input className="input pin" type="password" autoComplete="new-password" value={a} onChange={(e) => setA(e.target.value)} /></Field>
      <Field label={t("pin.again")} hint={t("pin.hint")}><input className="input pin" type="password" autoComplete="new-password" value={b} onChange={(e) => setB(e.target.value)} /></Field>
      {err && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{err}</p>}
      <button className="btn primary" disabled={busy || !a || !b}>{busy && <span className="spinner" />}{label}</button>
    </form>
  );
}

function Setup({ t, onDone }: { t: TFn; onDone: (seed: Uint8Array) => void }) {
  const [seed, setSeed] = useState<Uint8Array | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const take = (pem: string) => {
    setText(pem);
    try { setSeed(parseKey(pem)); setErr(""); } catch (e) { setSeed(null); setErr(errText(t, e)); }
  };
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="col" style={{ gap: 6 }}>
        <h1 style={{ fontSize: 26 }}>{t("setup.title")}</h1>
        <p className="small mute">{t("setup.text")}</p>
      </div>
      <button type="button" className={`file-drop${seed ? " done" : ""}`} onClick={() => file.current?.click()}>
        <span className="machine" style={{ padding: 0, background: "none", border: 0, boxShadow: "none" }}>
          <span className="orb"><Icon name={seed ? "check" : "key"} /></span>
        </span>
        <b>{seed ? t("setup.ok") : t("setup.file")}</b>
        {seed && <code className="tiny mute">{fingerprint(seed)}</code>}
      </button>
      <input ref={file} type="file" hidden accept=".pem,application/x-pem-file,text/plain,*/*"
        onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) take(await f.text()); }} />
      {!seed && (
        <textarea className="input code" rows={3} spellCheck={false} placeholder={t("setup.paste")} value={text}
          onChange={(e) => take(e.target.value)} />
      )}
      {err && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{err}</p>}
      {seed && (
        <PinPair t={t} busy={busy} label={t("pin.save")} onSubmit={async (pin) => {
          setBusy(true);
          try { await saveKey(seed, pin); onDone(seed); } finally { setBusy(false); }
        }} />
      )}
    </div>
  );
}

function Unlock({ t, onOpen, onForget }: { t: TFn; onOpen: (seed: Uint8Array) => void; onForget: () => void }) {
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [fails, setFails] = useState(() => Number(pref.get("fr.lic.fails") || 0));
  const [until, setUntil] = useState(() => Number(pref.get("fr.lic.until") || 0));
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const x = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(x); }, []);
  const wait = Math.max(0, Math.ceil((until - now) / 1000));
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (wait || !pin) return;
    setBusy(true);
    try {
      const seed = await openKey(pin);
      pref.set("fr.lic.fails", null);
      pref.set("fr.lic.until", null);
      onOpen(seed);
    } catch (ex) {
      const n = fails + 1;
      setFails(n);
      pref.set("fr.lic.fails", String(n));
      if (n >= 5) {  // after five wrong PINs every further try waits longer: 30 s, 60 s, 120 s ... up to 15 minutes
        const u = Date.now() + Math.min(900, 30 * 2 ** (n - 5)) * 1000;
        setUntil(u);
        pref.set("fr.lic.until", String(u));
      }
      setErr(errText(t, ex));
      setPin("");
    } finally { setBusy(false); }
  };
  return (
    <form className="col" style={{ gap: 16 }} onSubmit={submit}>
      <div className="col" style={{ gap: 6 }}>
        <h1 style={{ fontSize: 26 }}>{t("lock.title")}</h1>
        <p className="small mute">{t("lock.text")}</p>
      </div>
      <input className="input pin" type="password" autoFocus autoComplete="current-password" aria-label={t("lock.text")} value={pin}
        onChange={(e) => setPin(e.target.value)} disabled={!!wait} />
      {(err || wait > 0) && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{wait ? t("lock.wait", { n: wait }) : err}</p>}
      <button className="btn primary" disabled={busy || !pin || !!wait}>{busy && <span className="spinner" />}<Icon name="key" size={18} />{t("lock.open")}</button>
      <button type="button" className="btn ghost small" onClick={() => { if (confirm(t("lock.forget_confirm"))) onForget(); }}>{t("lock.forget")}</button>
    </form>
  );
}

function fingerprint(seed: Uint8Array): string {
  return (hex(ed25519.getPublicKey(seed)).slice(0, 32).toUpperCase().match(/..../g) ?? []).join(" ");
}

function Studio({ t, seed, head, toast, lock }: { t: TFn; seed: Uint8Array; head: React.ReactNode; toast: (s: string, alert?: boolean) => void; lock: () => void }) {
  const [tab, setTab] = useState("new");
  const [items, setItems] = useState<Issued[]>(() => history());
  return (
    <div className="app studio">
      <header className="topbar glass">
        <Brand t={t} />
        <Seg nav label={t("app")} value={tab} onChange={setTab}
          options={[{ value: "new", label: t("nav.new") }, { value: "issued", label: t("nav.issued") }, { value: "security", label: t("nav.security") }]} />
        {head}
      </header>
      <main key={tab} className="page pop">
        {tab === "new" && <Maker t={t} seed={seed} toast={toast} onIssued={(x) => setItems(remember(x))} />}
        {tab === "issued" && <IssuedList t={t} items={items} setItems={setItems} toast={toast} />}
        {tab === "security" && <Security t={t} seed={seed} toast={toast} lock={lock} />}
      </main>
    </div>
  );
}

function Kv({ t, x }: { t: TFn; x: Omit<Issued, "token" | "at"> }) {
  return (
    <dl className="kv">
      <dt>{t("kv.customer")}</dt><dd><b>{x.customer}</b></dd>
      <dt>{t("kv.until")}</dt><dd><b>{x.expires ?? t("kv.forever")}</b></dd>
      <dt>{t("kv.computer")}</dt><dd>{x.host || "—"}{x.vm ? ` · ${t("req.vm")}` : ""}</dd>
      <dt>{t("kv.mode")}</dt><dd>{t(`mode.${x.mode}`)}</dd>
      <dt>{t("kv.cameras")}</dt><dd>{x.cameras || t("kv.unlimited")}</dd>
      <dt>{t("kv.id")}</dt><dd className="mono">{x.id}</dd>
    </dl>
  );
}

async function deliver(t: TFn, toast: (s: string, alert?: boolean) => void, x: { customer: string; token: string }) {
  const name = `${x.customer.replace(/[^\p{L}\p{N}]+/gu, "_").slice(0, 40) || "licence"}.frlic`;
  try {
    const where = await sendOut(name, x.token, t("app"));
    if (where) toast(t("res.saved", { p: where }));
  } catch (e) { toast(errText(t, e), true); }
}

function Maker({ t, seed, toast, onIssued }: { t: TFn; seed: Uint8Array; toast: (s: string, alert?: boolean) => void; onIssued: (x: Issued) => void }) {
  const [code, setCode] = useState("");
  const [customer, setCustomer] = useState("");
  const [term, setTerm] = useState<Term>("1y");
  const [date, setDate] = useState("");
  const [mode, setMode] = useState<"any" | "hotel" | "market" | "bank">("any");
  const [cameras, setCameras] = useState("0");
  const [allowVm, setAllowVm] = useState(false);
  const [err, setErr] = useState("");
  const [made, setMade] = useState<Issued | null>(null);
  const [copied, setCopied] = useState(false);
  const result = useRef<HTMLElement>(null);
  // On a phone the result is below the form: bring it into view.
  useEffect(() => { if (made) result.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [made]);
  const req = useMemo<Request | LicenceError | null>(() => {
    if (code.replace(/[^A-Za-z2-7]/g, "").length < 40) return null;
    try { return openRequest(code, seed); } catch (e) { return e as LicenceError; }
  }, [code, seed]);
  const ok = req && !(req instanceof LicenceError) ? req : null;
  const make = () => {
    if (!ok) return;
    try {
      const { token, payload } = issue(seed, ok, { customer, term, date, mode, cameras: Number(cameras) || 0, allowVm });
      const { mk: _mk, fp: _fp, v: _v, ...rest } = payload;
      const item: Issued = { ...rest, token, at: new Date().toISOString() };
      onIssued(item);
      setMade(item);
      setErr("");
    } catch (e) { setErr(errText(t, e)); }
  };
  const again = () => { setMade(null); setCode(""); setCustomer(""); setAllowVm(false); setCopied(false); };
  const readings = ok ? ok.fp.filter((x) => x !== MISSING).length : 0;
  return (
    <div className="studio-grid">
      <section className="glass panel col" style={{ gap: 16 }}>
        <div className="row between wrap">
          <h2 style={{ fontSize: 18 }}>{t("req.title")}</h2>
          <div className="row" style={{ gap: 8 }}>
            {code && <button className="btn ghost small" onClick={() => { setCode(""); setMade(null); }}>{t("req.clear")}</button>}
            <button className="btn small" onClick={async () => { const s = await paste(); if (s) { setCode(s.trim()); setMade(null); } }}>
              <Icon name="paste" size={18} />{t("req.paste")}
            </button>
          </div>
        </div>
        <textarea className={`input code${ok ? " ready" : ""}`} rows={4} spellCheck={false} placeholder={t("req.hint")} value={code}
          onChange={(e) => { setCode(e.target.value); setMade(null); }} />
        {req instanceof LicenceError && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{errText(t, req)}</p>}
        {ok && (
          <div className="machine pop">
            <span className="orb"><Icon name="pc" /></span>
            <div className="col grow" style={{ gap: 2 }}>
              <b>{ok.host || "—"}</b>
              <span className="tiny mute">{t("req.readings", { n: readings })}</span>
              <span className="tiny mute">{t("req.created", { d: new Date(ok.created).toLocaleString(document.documentElement.lang || undefined, { dateStyle: "medium", timeStyle: "short" }) })}</span>
            </div>
            {ok.vm && <span className="chip warn">{t("req.vm")}</span>}
          </div>
        )}
        <Field label={t("f.customer")}><input className="input" value={customer} onChange={(e) => setCustomer(e.target.value)} maxLength={120} /></Field>
        <div className="col" style={{ gap: 8 }}>
          <span className="small mute" style={{ fontWeight: 500 }}>{t("f.term")}</span>
          <div className="seg-scroll">
            <Seg label={t("f.term")} value={term} onChange={setTerm}
              options={(["1m", "6m", "1y", "lifetime", "date"] as Term[]).map((x) => ({ value: x, label: t(`term.${x}`) }))} />
          </div>
        </div>
        {term === "date" && <Field label={t("f.date")}><input className="input" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>}
        <div className="row wrap" style={{ gap: 16, alignItems: "flex-end" }}>
          <div className="col" style={{ gap: 8 }}>
            <span className="small mute" style={{ fontWeight: 500 }}>{t("f.mode")}</span>
            <Seg label={t("f.mode")} value={mode} onChange={setMode} options={(["any", "hotel", "market", "bank"] as const).map((x) => ({ value: x, label: t(`mode.${x}`) }))} />
          </div>
          <div className="grow" style={{ minWidth: 170 }}>
            <Field label={t("f.cameras")}><input className="input mono" type="number" min={0} inputMode="numeric" value={cameras} onChange={(e) => setCameras(e.target.value)} /></Field>
          </div>
        </div>
        {ok?.vm && (
          <div className="col" style={{ gap: 6 }}>
            <Switch label={t("f.vm")} checked={allowVm} onChange={setAllowVm} />
            <span className="tiny mute">{t("f.vm_hint")}</span>
          </div>
        )}
        {err && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{err}</p>}
        <button className="btn primary" disabled={!ok || !customer.trim()} onClick={make}><Icon name="key" size={18} />{t("make")}</button>
      </section>
      <section ref={result} className="glass panel col" style={{ gap: 16, scrollMarginTop: 12 }}>
        {made ? (
          <div className="col pop" style={{ gap: 16 }}>
            <div className="row" style={{ gap: 12 }}>
              <span className="brand-mark"><Icon name="check" size={22} /></span>
              <h2 style={{ fontSize: 18 }}>{t("res.title")}</h2>
            </div>
            <Kv t={t} x={made} />
            <textarea className="input code" readOnly rows={7} value={made.token} onFocus={(e) => e.currentTarget.select()} />
            <div className="row wrap" style={{ gap: 10, justifyContent: "flex-end" }}>
              <button className="btn" onClick={async () => { await copy(made.token); setCopied(true); setTimeout(() => setCopied(false), 1600); }}>
                <Icon name={copied ? "check" : "copy"} size={18} />{t(copied ? "res.copied" : "res.copy")}
              </button>
              <button className="btn primary" onClick={() => deliver(t, toast, made)}>
                <Icon name={isNative ? "share" : "save"} size={18} />{t(isNative ? "res.share" : "res.save")}
              </button>
            </div>
            <button className="btn ghost" onClick={again}><Icon name="plus" size={18} />{t("res.another")}</button>
          </div>
        ) : (
          <>
            <h2 style={{ fontSize: 18 }}>{t("steps.title")}</h2>
            <div className="steps">
              {["step1", "step2", "step3"].map((k, i) => (
                <div key={k}><span className="orb">{i + 1}</span><span className="small">{t(k)}</span></div>
              ))}
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function IssuedList({ t, items, setItems, toast }: { t: TFn; items: Issued[]; setItems: (x: Issued[]) => void; toast: (s: string, alert?: boolean) => void }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const today = new Date().toISOString().slice(0, 10);
  const shown = items.filter((x) => `${x.customer} ${x.host} ${x.id}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <section className="glass panel col" style={{ gap: 14 }}>
      <div className="row wrap between" style={{ gap: 12 }}>
        <div className="row grow" style={{ gap: 10, minWidth: 240 }}>
          <Icon name="search" />
          <input className="input grow" placeholder={t("iss.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <span className="chip plain">{t("iss.count", { n: items.length })}</span>
        <button className="btn" disabled={!items.length} onClick={async () => {
          try { const p = await sendOut(`licences-${today}.csv`, "﻿" + toCsv(items), t("app")); if (p) toast(t("res.saved", { p })); } catch (e) { toast(errText(t, e), true); }
        }}><Icon name={isNative ? "share" : "save"} size={18} />{t("iss.export")}</button>
      </div>
      {!shown.length && <p className="empty">{t("iss.empty")}</p>}
      {shown.map((x) => {
        const left = x.expires ? Math.round((new Date(x.expires).getTime() - new Date(today).getTime()) / 86400000) : null;
        return (
          <div key={x.id} className="hist-item">
            <button className="grow col" style={{ gap: 2, background: "none", border: 0, textAlign: "left", color: "inherit", cursor: "pointer", minWidth: 200 }}
              onClick={() => setOpen(open === x.id ? null : x.id)} aria-expanded={open === x.id}>
              <b>{x.customer}</b>
              <span className="tiny mute">{x.host || "—"} · {x.issued} → {x.expires ?? t("kv.forever")}</span>
            </button>
            {left !== null && <span className={`chip ${left < 0 ? "red" : left <= 14 ? "warn" : "plain"}`}>{left < 0 ? t("iss.ended") : t("iss.left", { n: left })}</span>}
            <button className="btn icon" aria-label={t("res.copy")} onClick={async () => { await copy(x.token); toast(t("res.copied")); }}><Icon name="copy" /></button>
            <button className="btn icon" aria-label={t(isNative ? "res.share" : "res.save")} onClick={() => deliver(t, toast, x)}><Icon name={isNative ? "share" : "save"} /></button>
            <button className="btn icon" aria-label={t("iss.remove")} onClick={() => setItems(forget(x.id))}><Icon name="trash" /></button>
            {open === x.id && <div style={{ flexBasis: "100%" }}><Kv t={t} x={x} /></div>}
          </div>
        );
      })}
    </section>
  );
}

function Security({ t, seed, toast, lock }: { t: TFn; seed: Uint8Array; toast: (s: string, alert?: boolean) => void; lock: () => void }) {
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState("");
  const [err, setErr] = useState("");
  return (
    <div className="studio-grid">
      <section className="glass panel col" style={{ gap: 14 }}>
        <h2 style={{ fontSize: 18 }}>{t("sec.key")}</h2>
        <div className="machine">
          <span className="orb"><Icon name="key" /></span>
          <div className="col" style={{ gap: 2 }}>
            <span className="tiny mute">{t("sec.fp")}</span>
            <code className="mono small">{fingerprint(seed)}</code>
          </div>
        </div>
        <p className="small mute">{t("sec.kept")}</p>
        <p className="small mute">{t(isNative ? "sec.auto_phone" : "sec.auto")}</p>
        <div className="row wrap" style={{ gap: 10 }}>
          <button className="btn" onClick={lock}><Icon name="lock" size={18} />{t("sec.lock")}</button>
          <button className="btn ghost" onClick={() => { if (confirm(t("lock.forget_confirm"))) { forgetKey(); lock(); } }}>{t("lock.forget")}</button>
        </div>
      </section>
      <section className="glass panel col" style={{ gap: 14 }}>
        <h2 style={{ fontSize: 18 }}>{t("sec.change")}</h2>
        <Field label={t("sec.current")}><input className="input pin" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} /></Field>
        {err && <p role="alert" className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{err}</p>}
        <PinPair key={busy ? "busy" : "idle"} t={t} busy={busy} label={t("save")} onSubmit={async (pin) => {
          setBusy(true);
          try {
            await openKey(current);  // the current PIN is asked again before the key is sealed with a new one
            await saveKey(seed, pin);
            setCurrent(""); setErr("");
            toast(t("sec.done"));
          } catch (e) { setErr(errText(t, e)); } finally { setBusy(false); }
        }} />
      </section>
    </div>
  );
}
