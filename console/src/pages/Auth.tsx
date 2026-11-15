import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError, getServer, setServer, setToken, type User } from "../api";
import { LANG_NAMES, LANGS, type Lang } from "../i18n";
import { Field, Icon, Seg, Select } from "../ui";
import LicenseBox from "./License";

type T = (key: string, vars?: Record<string, string | number>) => string;

export default function Auth({ lang, setLang, t, onUser }: { lang: Lang; setLang: (l: Lang) => void; t: T; onUser: (u: User) => void }) {
  const [state, setState] = useState<"checking" | "offline" | "license" | "setup" | "login">("checking");
  const [modes, setModes] = useState(["hotel", "market"]);
  const [server, setServerInput] = useState(getServer());
  const [form, setForm] = useState({ username: "", password: "", password2: "", display_name: "", site_mode: "hotel" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const check = useCallback(() => {
    setState("checking");
    api<{ needs_setup: boolean; license?: string; license_mode?: string }>("/api/bootstrap")
      .then((b) => {
        // No valid licence: nothing else is offered. After a licence has run out, signing in still
        // works so the stored records can be looked at.
        const lic = b.license ?? "valid";
        if (lic !== "valid" && (lic !== "expired" || b.needs_setup)) return setState("license");
        if (b.license_mode === "hotel" || b.license_mode === "market") {  // the licence decides the site type
          setModes([b.license_mode]);
          setForm((f) => ({ ...f, site_mode: b.license_mode as string }));
        }
        setState(b.needs_setup ? "setup" : "login");
      })
      .catch(() => setState("offline"));
  }, []);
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
      <form className="panel glass pop" onSubmit={submit}>
        <div className="row between">
          <div className="brand"><span className="brand-mark"><Icon name="scan" size={22} /></span>Face Recognition</div>
          <Select label={t("set.language")} value={lang} onChange={setLang}
            options={LANGS.map((l) => ({ value: l, label: LANG_NAMES[l] }))}
            pill={<><Icon name="globe" size={18} />{lang.toUpperCase()}</>} />
        </div>

        {state === "checking" && <p className="mute">{t("loading")}</p>}

        {state === "offline" && (
          <>
            <p style={{ color: "var(--danger)", fontWeight: 600 }}>{t("auth.no_connection")}</p>
            <Field label={t("auth.server")} hint={t("auth.server_hint")}>
              <input className="input mono" value={server} onChange={(e) => setServerInput(e.target.value)} />
            </Field>
            <button type="button" className="btn primary" onClick={() => { setServer(server); check(); }}>{t("connect")}</button>
            <p className="tiny mute">{t("auth.tls_hint")}</p>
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
