import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { isDesktop, localEngine, parseAddress, quit, startEngine } from "./desktop";
import { api, ApiError, getServer, getToken, pref, setToken, socket, type Ev, type PassportRead, type Role, type Settings, type Stats, type User } from "./api";
import { LANG_NAMES, LANGS, translate, type Lang } from "./i18n";
import Accounts from "./pages/Accounts";
import Auth from "./pages/Auth";
import Cameras from "./pages/Cameras";
import Events from "./pages/Events";
import Live from "./pages/Live";
import People from "./pages/People";
import SettingsPage from "./pages/SettingsPage";
import { AppCtx, beep, Icon, Seg, type Ctx, Modal } from "./ui";

const RANK: Record<Role, number> = { viewer: 1, admin: 2, superadmin: 3 };
type Toast = { id: number; text: string; kind: "info" | "alert" };

export default function App() {
  const [lang, setLangState] = useState<Lang>(() => (LANGS.includes(pref.get("fr.lang") as Lang) ? (pref.get("fr.lang") as Lang) : "en"));
  const [theme, setThemeState] = useState<string>(() => pref.get("fr.theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  const [user, setUser] = useState<User | null>(null);
  const [checked, setChecked] = useState(false);
  const [page, setPage] = useState("live");
  const [pageArg, setPageArg] = useState<unknown>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [lastEvents, setLastEvents] = useState<Ev[]>([]);
  const [menu, setMenu] = useState<"" | "lang" | "user">("");
  const [power, setPower] = useState(false);
  const [engineState, setEngineState] = useState<{ state: string; reembed: { running: boolean; done: number; total: number } } | null>(null);
  const [passport, setPassport] = useState<PassportRead | null>(null);
  const [lic, setLic] = useState<{ state: string; days_left: number | null; warn: boolean } | null>(null);
  // The link to the engine: "lost" while it cannot be reached, "starting" while this computer's engine is being started again.
  const [link, setLink] = useState<"ok" | "lost" | "starting">("ok");
  const lostTimer = useRef(0);
  const linkRef = useRef(link);
  linkRef.current = link;
  const lastStart = useRef(0);
  const settingsRef = useRef<Settings | null>(null);
  settingsRef.current = settings;

  useEffect(() => { document.documentElement.dataset.theme = theme; pref.set("fr.theme", theme); }, [theme]);
  useEffect(() => { document.documentElement.lang = lang; pref.set("fr.lang", lang); }, [lang]);

  const t = useCallback((key: string, vars?: Record<string, string | number>) => translate(lang, key, vars), [lang]);
  const toast = useCallback((text: string, kind: "info" | "alert" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((x) => [...x.slice(-3), { id, text, kind }]);
    setTimeout(() => setToasts((x) => x.filter((y) => y.id !== id)), kind === "alert" ? 9000 : 4000);
  }, []);
  const reloadSettings = useCallback(() => { api<Settings>("/api/settings").then(setSettings).catch(() => undefined); }, []);

  // Restore the session on start.
  useEffect(() => {
    if (!getToken()) { setChecked(true); return; }
    api<User>("/api/me").then(setUser).catch((e) => { if (e instanceof ApiError && e.status === 401) setToken(null); }).finally(() => setChecked(true));
  }, []);

  // Live events and counters for the whole console.
  useEffect(() => {
    if (!user) return;
    reloadSettings();
    api<Ev[]>("/api/events?limit=30").then(setLastEvents).catch(() => undefined);
    const onLink = (open: boolean) => {
      clearTimeout(lostTimer.current);
      if (open) {
        if (linkRef.current !== "ok") toast(translate(lang, "link.back"));
        setLink("ok");
        return;
      }
      // A short drop is not worth a word; a longer one is, and this computer's own engine is started again.
      lostTimer.current = window.setTimeout(async () => {
        if (linkRef.current === "ok") setLink("lost");
        if (!isDesktop() || !parseAddress(getServer())?.loopback || Date.now() - lastStart.current < 25000) return;
        if (!(await localEngine())) return;
        lastStart.current = Date.now();
        setLink("starting");
        startEngine().catch(() => setLink("lost"));
      }, 2500);
    };
    const stop = socket("/api/ws/events", (m) => {
      const msg = JSON.parse(m.data as string);
      if (msg.type === "stats") {
        setStats(msg.stats);
        setEngineState({ state: msg.state, reembed: msg.reembed });
        if (msg.license) {
          setLic(msg.license);
          // The licence was removed or no longer fits this computer: back to the licence screen.
          if (!["valid", "expired"].includes(msg.license.state)) window.dispatchEvent(new Event("fr-signed-out"));
        }
      }
      if (msg.type === "passport") { setPassport(msg.read); beep(); }
      if (msg.type === "event") {
        const ev: Ev = msg.event;
        setLastEvents((x) => [ev, ...x].slice(0, 60));
        if (ev.kind === "alert") {
          toast(`${translate(lang, `rule.${ev.rule}`)} · ${ev.person_name || translate(lang, "live.unknown_person")} · ${ev.camera_name}`, "alert");
          if (settingsRef.current?.rules.alert_sound) beep();
        }
      }
    }, onLink);
    return () => { stop(); clearTimeout(lostTimer.current); };
  }, [user, lang, toast, reloadSettings]);

  const logout = useCallback(() => {
    api("/api/logout", { method: "POST" }).catch(() => undefined);
    setToken(null); setUser(null); setMenu("");
  }, []);

  // A passport reader that types like a keyboard: catch the burst wherever the focus is, as long as it
  // is not in a text field (the passport box of the person form reads its own input).
  useEffect(() => {
    if (!user || RANK[user.role] < RANK.admin) return;
    let buf = "", last = 0, timer = 0;
    const flush = () => {
      const text = buf; buf = "";
      if (text.replace(/[^A-Z0-9<]/g, "").length < 60) return;
      api<PassportRead>("/api/mrz/parse", { method: "POST", json: { text } })
        .then((r) => { if (r.ok) { setPassport({ ...r, source: "keyboard" }); beep(); } }).catch(() => undefined);
    };
    const key = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable)) return;
      const now = performance.now();
      if (now - last > 150) buf = "";  // people type slower than this; a reader does not
      last = now;
      if (e.key === "Enter") buf += "\n"; else if (e.key.length === 1) buf += e.key.toUpperCase(); else return;
      clearTimeout(timer);
      timer = window.setTimeout(flush, 350);
    };
    window.addEventListener("keydown", key, true);
    return () => { window.removeEventListener("keydown", key, true); clearTimeout(timer); };
  }, [user]);
  useEffect(() => {
    const out = () => { setToken(null); setUser(null); setMenu(""); };
    window.addEventListener("fr-signed-out", out);
    return () => window.removeEventListener("fr-signed-out", out);
  }, []);

  const ctx = useMemo<Ctx | null>(() => user && {
    user, lang, t, toast, settings, reloadSettings,
    can: (role: Role) => RANK[user.role] >= RANK[role],
    go: (p: string, arg?: unknown) => { setPage(p); setPageArg(arg ?? null); },
  }, [user, lang, t, toast, settings, reloadSettings]);

  if (!checked) return null;
  if (!user || !ctx) return <Auth lang={lang} setLang={setLangState} t={t} onUser={(u) => { setUser(u); setPage("live"); }} />;

  const tabs = ["live", "people", "cameras", "events", ...(user.role === "superadmin" ? ["accounts"] : []), "settings"];
  const current = tabs.includes(page) ? page : "live";

  return (
    <AppCtx.Provider value={ctx}>
      <div className="app" onClick={() => menu && setMenu("")}>
        <header className="topbar glass">
          <div className="brand"><span className="brand-mark"><Icon name="scan" size={22} /></span>Face Recognition</div>
          <Seg nav label="Main" value={current} onChange={(p) => ctx.go(p)}
            options={tabs.map((p) => ({ value: p, label: t(`nav.${p}`) }))} />
          <div className="row" style={{ gap: 8 }}>
            <div style={{ position: "relative" }}>
              <button className="btn round" aria-haspopup="menu" aria-expanded={menu === "lang"}
                onClick={(e) => { e.stopPropagation(); setMenu(menu === "lang" ? "" : "lang"); }}>
                <Icon name="globe" size={18} />{lang.toUpperCase()}
              </button>
              {menu === "lang" && (
                <div className="menu glass pop" role="menu">
                  {LANGS.map((l) => (
                    <button key={l} role="menuitemradio" aria-checked={l === lang} onClick={() => setLangState(l)}>{LANG_NAMES[l]}</button>
                  ))}
                </div>
              )}
            </div>
            <button className="btn icon" aria-label={theme === "dark" ? t("set.light") : t("set.dark")}
              onClick={() => setThemeState(theme === "dark" ? "light" : "dark")}>
              <Icon name={theme === "dark" ? "sun" : "moon"} />
            </button>
            {(isDesktop() || RANK[user.role] >= RANK.admin) && (
              <button className="btn icon" aria-label={t("power.title")} title={t("power.title")} onClick={() => setPower(true)}>
                <Icon name="power" />
              </button>
            )}
            <div style={{ position: "relative" }}>
              <button className="btn round" aria-haspopup="menu" aria-expanded={menu === "user"} style={{ paddingLeft: 6 }}
                onClick={(e) => { e.stopPropagation(); setMenu(menu === "user" ? "" : "user"); }}>
                <span className="chip" style={{ width: 32, height: 32, padding: 0, justifyContent: "center" }}>
                  {(user.display_name || user.username).slice(0, 2).toUpperCase()}
                </span>
                {t(`role.${user.role}`)}
              </button>
              {menu === "user" && (
                <div className="menu glass pop" role="menu">
                  <div className="small mute" style={{ padding: "8px 14px" }}>{user.display_name}<br />@{user.username}</div>
                  <button role="menuitem" onClick={logout}><span className="row"><Icon name="out" size={18} />{t("auth.logout")}</span></button>
                </div>
              )}
            </div>
          </div>
        </header>

        {power && (
          <PowerDialog t={t} role={user.role} onClose={() => setPower(false)} toast={toast} />
        )}
        {link !== "ok" && (
          <div className="glass panel pop row" role="alert" style={{ padding: "14px 20px", gap: 14 }}>
            <span className="spinner" style={{ color: "var(--signal)" }} />
            <div className="col grow" style={{ gap: 2 }}>
              <b className="small">{t(link === "starting" ? "link.starting" : "link.lost")}</b>
              <span className="tiny mute">{t(link === "starting" ? "link.starting_hint" : "link.lost_hint")}</span>
            </div>
          </div>
        )}
        {link === "ok" && engineState?.state === "loading" && (
          <div className="glass panel pop row" role="status" style={{ padding: "14px 20px", gap: 14 }}>
            <span className="dot wait" />
            <div className="col grow" style={{ gap: 2 }}>
              <b className="small">
                {engineState.reembed.running && engineState.reembed.total > 0
                  ? t("eng.reembed", { done: engineState.reembed.done, total: engineState.reembed.total }) : t("eng.loading")}
              </b>
              <span className="tiny mute">{t("eng.loading_hint")}</span>
            </div>
          </div>
        )}

        {lic && (lic.state === "expired" || lic.warn) && (
          <div className="glass panel row wrap" role="alert" style={{ padding: "14px 20px", gap: 14 }}>
            <Icon name="alert" />
            <b className="small grow" style={{ color: lic.state === "expired" ? "var(--danger)" : undefined }}>
              {lic.state === "expired" ? t("lic.banner_expired") : t("lic.banner_warn", { n: lic.days_left ?? 0 })}
            </b>
            {user.role === "superadmin" && (
              <button className="btn" onClick={() => { try { sessionStorage.setItem("fr.tab", "license"); } catch { /* opens on the first tab */ } ctx.go("settings", { tab: "license", at: Date.now() }); }}>
                {t("lic.renew")}
              </button>
            )}
          </div>
        )}
        {passport && (
          <div className="glass panel pop row wrap" role="status" style={{ padding: "14px 20px", gap: 14 }}>
            <Icon name="passport" />
            <div className="col grow" style={{ gap: 2 }}>
              <b className="small">{t("pass.arrived", { name: passport.full_name || "?" })}</b>
              <span className="tiny mute mono">{[passport.doc_number, passport.nationality, passport.birth_date].filter(Boolean).join(" · ")}</span>
            </div>
            {!passport.valid && <span className="chip warn">{t("people.mrz_bad")}</span>}
            <button className="btn primary" onClick={() => { ctx.go("people", { create: "passport", read: passport }); setPassport(null); }}>
              <Icon name="plus" size={18} />{t("pass.new_person")}
            </button>
            <button className="btn" onClick={() => setPassport(null)}>{t("pass.dismiss")}</button>
          </div>
        )}
        <main key={current} className="page">
          {current === "live" && <Live stats={stats} events={lastEvents} />}
          {current === "people" && <People arg={pageArg} />}
          {current === "cameras" && <Cameras />}
          {current === "events" && <Events fresh={lastEvents[0]?.id ?? 0} />}
          {current === "accounts" && <Accounts />}
          {current === "settings" && <SettingsPage theme={theme} setTheme={setThemeState} setLang={setLangState} onServerChange={logout} />}
        </main>

        <div className="toasts" aria-live="assertive">
          {toasts.map((x) => (
            <div key={x.id} className={`toast glass ${x.kind}`}>
              {x.kind === "alert" && <span style={{ color: "var(--danger)" }}><Icon name="alert" /></span>}
              {x.text}
            </div>
          ))}
        </div>
      </div>
    </AppCtx.Provider>
  );
}

/** Stop the engine (cameras released, nothing recognised) and close, or close the window only. */
function PowerDialog({ t, role, onClose, toast }: { t: (k: string, v?: Record<string, string | number>) => string; role: Role; onClose: () => void; toast: (s: string, kind?: "info" | "alert") => void }) {
  const [busy, setBusy] = useState(false);
  const [stopped, setStopped] = useState(false);
  const local = !!parseAddress(getServer())?.loopback;
  const mayStop = role === "superadmin" || (RANK[role] >= RANK.admin && local);
  const stop = async () => {
    setBusy(true);
    try {
      await api("/api/system/shutdown", { method: "POST" });
      if (isDesktop()) await quit(); else setStopped(true);
    } catch (e) { toast(e instanceof ApiError && e.code === "forbidden" ? t("power.no_right") : t("err.network"), "alert"); }
    finally { setBusy(false); }
  };
  return (
    <Modal title={t("power.title")} onClose={onClose}>
      {stopped ? <p>{t("power.stopped")}</p> : (
        <div className="col" style={{ gap: 14 }}>
          {RANK[role] >= RANK.admin && (
            <div className="col" style={{ gap: 6 }}>
              <button className="btn primary" disabled={busy || !mayStop} onClick={stop}>
                {busy && <span className="spinner" />}<Icon name="power" size={18} />{t("power.stop")}
              </button>
              <span className="tiny mute">{mayStop ? (local ? t("power.stop_hint") : `${t("power.stop_server")} ${t("power.stop_hint")}`) : t("power.no_right")}</span>
            </div>
          )}
          {isDesktop() && (
            <div className="col" style={{ gap: 6 }}>
              <button className="btn" disabled={busy} onClick={() => quit()}>{t("power.close")}</button>
              <span className="tiny mute">{t("power.close_hint")}</span>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}
