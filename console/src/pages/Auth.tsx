import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { isDesktop, LOCAL, localEngine, parseAddress, portOpen, startEngine, trustLocalEngine, trustServer } from "../desktop";
import { SITE_MODES, type SiteMode } from "../site";
import { api, ApiError, getServer, setServer, setToken, type User } from "../api";
import { LANG_NAMES, LANGS, type Lang } from "../i18n";
import { Field, Icon, Logo, Seg, Select } from "../ui";
import LicenseBox from "./License";

type T = (key: string, vars?: Record<string, string | number>) => string;

export default function Auth({ lang, setLang, t, onUser }: { lang: Lang; setLang: (l: Lang) => void; t: T; onUser: (u: User) => void }) {
  const [state, setState] = useState<"checking" | "starting" | "offline" | "license" | "setup" | "login">("checking");
  // Why the engine could not be reached, as far as the desktop window can tell.
  const [problem, setProblem] = useState<"" | "http" | "not_running" | "not_started" | "certificate" | "unreachable">("");
  const [hasLocal, setHasLocal] = useState(false);
  const started = useRef(false);
  useEffect(() => { localEngine().then(setHasLocal); }, []);
  const [modes, setModes] = useState<string[]>(SITE_MODES);
  const [server, setServerInput] = useState(getServer());
  const [form, setForm] = useState({ username: "", password: "", password2: "", display_name: "", site_mode: "hotel" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  /** Find out why the engine does not answer, and fix what can be fixed here: start it, if it is this computer's. */
  const diagnose = useCallback(async (): Promise<boolean> => {
    const a = parseAddress(getServer());
    if (!a) { setProblem("unreachable"); return false; }
    if (!a.https) { setProblem("http"); return false; }
    if (!isDesktop()) { setProblem("unreachable"); return false; }
    if (await portOpen(a.host, a.port)) { setProblem("certificate"); return false; }
    if (!a.loopback) { setProblem("unreachable"); return false; }
    if (!(await localEngine()) || started.current) { setProblem(started.current ? "not_started" : "not_running"); return false; }
    // The engine of this computer is not running (stopped with the stop button, or not yet started): start it.
    started.current = true;
    setState("starting");
    try { await startEngine(); } catch { setProblem("not_started"); return false; }
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      try { await api("/api/health"); return true; } catch { /* still starting */ }
    }
    setProblem("not_started");
    return false;
  }, []);

  const check = useCallback(() => {
    setState("checking");
    api<{ needs_setup: boolean; license?: string; license_mode?: string }>("/api/bootstrap")
      .then((b) => {
        setProblem("");
        // No valid licence: nothing else is offered. After a licence has run out, signing in still
        // works so the stored records can be looked at.
        const lic = b.license ?? "valid";
        if (lic !== "valid" && (lic !== "expired" || b.needs_setup)) return setState("license");
        if (SITE_MODES.includes(b.license_mode as SiteMode)) {  // the licence decides the site type
          setModes([b.license_mode as string]);
          setForm((f) => ({ ...f, site_mode: b.license_mode as string }));
        }
        setState(b.needs_setup ? "setup" : "login");
      })
      .catch(async () => {
        if (await diagnose()) return check();
        setState("offline");
      });
  }, [diagnose]);
  useEffect(check, [check]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    if (state === "setup") {
      if (form.password.length < 8) return setError(t("err.password_short"));
      if (form.password !== form.password2) return setError(t("err.password_mismatch"));
    }
    setBusy(true);
    try {
      const body = state === "setup"
        ? { username: form.username, password: form.password, display_name: form.display_name, site_mode: form.site_mode }
        : { username: form.username, password: form.password };
      const res = await api<{ token: string; user: User }>(state === "setup" ? "/api/setup" : "/api/login", { method: "POST", json: body });
      setToken(res.token);
      onUser(res.user);
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "";
      const key = `err.${code}`;
      setError(t(key) !== key ? t(key) : t(code === "network" ? "err.network" : "err.generic"));
    } finally {
      setBusy(false);
    }
  };

  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <div className="auth">
      <aside className="auth-hero" aria-hidden="true">
        <div className="hero-rings"><i /><i /><i /></div>
        <div className="hero-body">
          <Logo size={72} />
          <h1>Nobatçy</h1>
          <p>{t("auth.tagline")}</p>
          <ul>
            <li><Icon name="scan" size={18} />{t("auth.f1")}</li>
            <li><Icon name="siren" size={18} />{t("auth.f2")}</li>
            <li><Icon name="staff" size={18} />{t("auth.f3")}</li>
          </ul>
        </div>
      </aside>
      <form className="panel glass pop" onSubmit={submit}>
        <div className="row between">
          <div className="brand"><Logo size={44} />Nobatçy</div>
          <Select label={t("set.language")} value={lang} onChange={setLang}
            options={LANGS.map((l) => ({ value: l, label: LANG_NAMES[l] }))}
            pill={<><Icon name="globe" size={18} />{lang.toUpperCase()}</>} />
        </div>

        {state === "checking" && <p className="mute">{t("loading")}</p>}
        {state === "starting" && (
          <div className="row" style={{ gap: 12 }} role="status"><span className="spinner" /><span>{t("auth.starting")}</span></div>
        )}

        {state === "offline" && (
          <>
            <div className="col" style={{ gap: 6 }}>
              <p style={{ color: "var(--danger)", fontWeight: 600 }}>{t(`auth.problem.${problem || "unreachable"}`)}</p>
              <p className="small mute">{t(`auth.problem.${problem || "unreachable"}_hint`, { address: getServer() })}</p>
            </div>
            {problem === "certificate" && (() => {
              const a = parseAddress(getServer());
              const local = !!a?.loopback && hasLocal;
              return (
                <button type="button" className="btn primary" disabled={busy} onClick={async () => {
                  if (!a) return;
                  setBusy(true);
                  try {
                    if (local) { await trustLocalEngine(); check(); } else { await trustServer(a.host, a.port); }
                  } catch { setError(t("auth.trust_declined")); } finally { setBusy(false); }
                }}><Icon name="check" size={18} />{t(local ? "auth.trust_this" : "auth.trust_server")}</button>
              );
            })()}
            {hasLocal && getServer() !== LOCAL && (
              <button type="button" className="btn primary" onClick={() => { setServer(LOCAL); setServerInput(LOCAL); started.current = false; check(); }}>
                {t("auth.this_pc")}
              </button>
            )}
            <Field label={t("auth.server")} hint={t("auth.server_hint")}>
              <input className="input mono" value={server} onChange={(e) => setServerInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") { setServer(server); setServerInput(getServer()); started.current = false; check(); } }} />
            </Field>
            {error && <p role="alert" className="small" style={{ color: "var(--danger)" }}>{error}</p>}
            <button type="button" className="btn" onClick={() => { setServer(server); setServerInput(getServer()); started.current = false; check(); }}>{t("connect")}</button>
          </>
        )}
        {state === "license" && (
          <>
            <div className="col" style={{ gap: 6 }}>
              <h1 style={{ fontSize: 26 }}>{t("lic.title")}</h1>
              <p className="small mute">{t("lic.need")}</p>
            </div>
            <LicenseBox t={t} onValid={check} />
            <button type="button" className="btn ghost small" onClick={() => setState("offline")}>{t("auth.server")}: {getServer()}</button>
          </>
        )}

        {(state === "setup" || state === "login") && (
          <>
            <div className="col" style={{ gap: 6 }}>
              <h1 style={{ fontSize: 26 }}>{t(state === "setup" ? "auth.first_run" : "auth.welcome")}</h1>
              {state === "setup" && <p className="small mute">{t("auth.first_hint")}</p>}
            </div>
            {state === "setup" && (
              <>
                <div className="col" style={{ gap: 8 }}>
                  <span className="small mute" style={{ fontWeight: 500 }}>{t("auth.site_mode")}</span>
                  <Seg value={form.site_mode} onChange={(v) => setForm({ ...form, site_mode: v })}
                    options={modes.map((m) => ({ value: m, label: t(`mode.${m}`) }))} />
                  <span className="tiny mute">{t(`modedesc.${form.site_mode}`)}</span>
                  <span className="tiny" style={{ fontWeight: 600 }}>{t("auth.site_mode_once")}</span>
                </div>
                <Field label={t("auth.display_name")}><input className="input" value={form.display_name} onChange={set("display_name")} /></Field>
              </>
            )}
            <Field label={t("auth.username")}>
              <input className="input" required minLength={3} autoFocus={state === "login"} autoComplete="username" value={form.username} onChange={set("username")} />
            </Field>
            <Field label={t("auth.password")}>
              <input className="input" type="password" required autoComplete={state === "setup" ? "new-password" : "current-password"}
                value={form.password} onChange={set("password")} />
            </Field>
            {state === "setup" && (
              <Field label={t("auth.password2")}>
                <input className="input" type="password" required autoComplete="new-password" value={form.password2} onChange={set("password2")} />
              </Field>
            )}
            {error && <p role="alert" style={{ color: "var(--danger)", fontSize: 14, fontWeight: 600 }}>{error}</p>}
            <button className="btn primary" disabled={busy}>{t(state === "setup" ? "auth.create" : "auth.login")}</button>
            <button type="button" className="btn ghost small" onClick={() => setState("offline")}>{t("auth.server")}: {getServer()}</button>
          </>
        )}
      </form>
    </div>
  );
}
