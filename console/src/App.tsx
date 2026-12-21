import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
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
import Staff from "./pages/Staff";
import { AppCtx, beep, Field, Icon, Logo, type Ctx, Modal } from "./ui";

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
  const [link, setLink] = useState<"ok" | "lost" | "starting" | "stopped">("ok");
  const stoppedRef = useRef(false);  // stopped on purpose from the power menu: not started again behind the user's back
  const lostTimer = useRef(0);
  const linkRef = useRef(link);
  linkRef.current = link;
  const lastStart = useRef(0);
  const settingsRef = useRef<Settings | null>(null);
  settingsRef.current = settings;

  const firstTheme = useRef(true);
  useEffect(() => {
    const root = document.documentElement;
    // Colours glide from one theme to the other instead of jumping (not on the first paint).
    if (!firstTheme.current) {
      root.classList.add("theming");
      window.setTimeout(() => root.classList.remove("theming"), 520);
    }
    firstTheme.current = false;
    root.dataset.theme = theme;
    pref.set("fr.theme", theme);
  }, [theme]);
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
        stoppedRef.current = false;
        setLink("ok");
        return;
      }
      // A short drop is not worth a word; a longer one is, and this computer's own engine is started again.
      lostTimer.current = window.setTimeout(async () => {
        if (stoppedRef.current) return;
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
        const ev: Ev & { update?: boolean } = msg.event;
        if (ev.update) {
          // The same sighting, known better now: correct the line already shown, no second alarm.
          setLastEvents((x) => x.some((e) => e.id === ev.id) ? x.map((e) => (e.id === ev.id ? ev : e)) : [ev, ...x].slice(0, 60));
          return;
        }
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

  // The highlight behind the chosen menu item glides to it (measured, so it follows any label length).
  const navRef = useRef<HTMLElement>(null);
  const [glow, setGlow] = useState({ y: 0, h: 0 });
  const placeGlow = useCallback(() => {
    const el = navRef.current?.querySelector<HTMLElement>('button[aria-current="page"]');
    setGlow((g) => (el ? (g.y === el.offsetTop && g.h === el.offsetHeight ? g : { y: el.offsetTop, h: el.offsetHeight }) : g));
  }, []);
  useLayoutEffect(placeGlow);
  useEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const ro = new ResizeObserver(placeGlow);
    ro.observe(nav);
    return () => ro.disconnect();
  }, [placeGlow, user]);

  if (!checked) return null;
  if (!user || !ctx) return <Auth lang={lang} setLang={setLangState} t={t} onUser={(u) => { setUser(u); setPage("live"); }} />;

  const tabs = ["live", "people", ...(RANK[user.role] >= RANK.admin ? ["staff"] : []), "cameras", "events",
    ...(user.role === "superadmin" ? ["accounts"] : []), "settings"];
  const current = tabs.includes(page) ? page : "live";

  return (
    <AppCtx.Provider value={ctx}>
      <div className="app" onClick={() => menu && setMenu("")}>
        <aside className="side" aria-label={t("nav.menu")}>
          <div className="brand"><Logo size={38} /><span>Nobatçy<small>{t(`mode.${settings?.site_mode ?? "hotel"}`)}</small></span></div>
          <div className="nav-label">{t("nav.menu")}</div>
          <nav className="nav" ref={navRef}>
            <span className="nav-glow" aria-hidden="true" style={{ transform: `translateY(${glow.y}px)`, height: glow.h, opacity: glow.h ? 1 : 0 }} />
            {tabs.map((p) => (
              <button key={p} aria-current={p === current ? "page" : undefined} title={t(`nav.${p}`)} onClick={() => ctx.go(p)}>
                <Icon name={p} size={19} /><span>{t(`nav.${p}`)}</span>
                {p === "events" && (stats?.alerts_today ?? 0) > 0 && <b className="badge">{Math.min(99, stats?.alerts_today ?? 0)}</b>}
              </button>
            ))}
          </nav>
          <div className="side-foot">
            <div style={{ position: "relative" }}>
              <button className="me" aria-haspopup="menu" aria-expanded={menu === "user"}
                onClick={(e) => { e.stopPropagation(); setMenu(menu === "user" ? "" : "user"); }}>
                <span className="av">{(user.display_name || user.username).slice(0, 2).toUpperCase()}</span>
                <div className="grow"><b className="ellipsis">{user.display_name || user.username}</b><span>{t(`role.${user.role}`)}</span></div>
              </button>
              {menu === "user" && (
                <div className="menu pop" role="menu">
                  <div className="small mute" style={{ padding: "8px 12px" }}>{user.display_name}<br />@{user.username}</div>
                  <button role="menuitem" onClick={logout}><span className="row"><Icon name="out" size={18} />{t("auth.logout")}</span></button>
                </div>
              )}
            </div>
          </div>
        </aside>

        <div className="main">
          <header className="topbar">
            <div className="col" style={{ gap: 1 }}>
              <span className="crumb"><Icon name={current} size={15} />Nobatçy</span>
              <h1>{t(`nav.${current}`)}</h1>
            </div>
            <div className="top-tools">
              <span className="status-pill" role="status">
                <span className={`dot ${link === "ok" && engineState?.state !== "loading" ? "on" : link === "stopped" || link === "lost" ? "off" : "wait"}`} />
                <b>{t(link === "ok" ? (engineState?.state === "loading" ? "hdr.loading" : "hdr.running") : link === "stopped" ? "hdr.stopped" : link === "starting" ? "hdr.starting" : "hdr.lost")}</b>
                {link === "ok" && stats && <span className="mono">· {stats.cameras_online}/{stats.cameras_total} {t("hdr.cams")}</span>}
              </span>
              <Clock lang={lang} />
              <span className="vsep" />
              <div style={{ position: "relative" }}>
                <button className="btn ghost" aria-haspopup="menu" aria-expanded={menu === "lang"}
                  onClick={(e) => { e.stopPropagation(); setMenu(menu === "lang" ? "" : "lang"); }}>
                  <Icon name="globe" size={18} />{lang.toUpperCase()}
                </button>
                {menu === "lang" && (
                  <div className="menu pop" role="menu">
                    {LANGS.map((l) => (
                      <button key={l} role="menuitemradio" aria-checked={l === lang} onClick={() => setLangState(l)}>{LANG_NAMES[l]}</button>
                    ))}
                  </div>
                )}
              </div>
              <button className="btn ghost icon" aria-label={theme === "dark" ? t("set.light") : t("set.dark")} title={theme === "dark" ? t("set.light") : t("set.dark")}
                onClick={() => setThemeState(theme === "dark" ? "light" : "dark")}>
                <Icon name={theme === "dark" ? "sun" : "moon"} />
              </button>
              {user.role === "superadmin" && (
                <button className="btn ghost icon" aria-label={t("power.title")} title={t("power.title")} onClick={() => setPower(true)}>
                  <Icon name="power" />
                </button>
              )}
            </div>
          </header>

          {power && (
            <PowerDialog t={t} onClose={() => setPower(false)} onStopped={() => { stoppedRef.current = true; setLink("stopped"); }} />
          )}
          <div className="content">
            {link === "stopped" && (
              <div className="banner danger pop" role="alert">
                <Icon name="power" />
                <div className="col grow" style={{ gap: 2 }}>
                  <b className="small">{t("link.stopped")}</b>
                  <span className="tiny mute">{t(isDesktop() && parseAddress(getServer())?.loopback ? "link.stopped_hint" : "link.stopped_remote")}</span>
                </div>
                {isDesktop() && parseAddress(getServer())?.loopback && (
                  <button className="btn primary" onClick={() => {
                    stoppedRef.current = false; lastStart.current = Date.now(); setLink("starting");
                    startEngine().catch(() => setLink("lost"));
                  }}><Icon name="power" size={18} />{t("link.start")}</button>
                )}
              </div>
            )}
            {link !== "ok" && link !== "stopped" && (
              <div className="banner warn pop" role="alert">
                <span className="spinner" style={{ color: "var(--signal)" }} />
                <div className="col grow" style={{ gap: 2 }}>
                  <b className="small">{t(link === "starting" ? "link.starting" : "link.lost")}</b>
                  <span className="tiny mute">{t(link === "starting" ? "link.starting_hint" : "link.lost_hint")}</span>
                </div>
              </div>
            )}
            {link === "ok" && engineState?.state === "loading" && (
              <div className="banner warn pop" role="status">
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
              <div className={`banner ${lic.state === "expired" ? "danger" : "warn"}`} role="alert">
                <Icon name="alert" />
                <b className="small grow">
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
              <div className="banner pop" role="status">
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
              {current === "staff" && <Staff />}
              {current === "settings" && <SettingsPage theme={theme} setTheme={setThemeState} setLang={setLangState} onServerChange={logout} />}
            </main>
          </div>
        </div>

        <div className="toasts" aria-live="assertive">
          {toasts.map((x) => (
            <div key={x.id} className={`toast glass ${x.kind}`} style={{ ["--life" as string]: x.kind === "alert" ? "9s" : "4s" }}>
              <span className="toast-icon"><Icon name={x.kind === "alert" ? "alert" : "check"} size={18} /></span>
              <span className="grow">{x.text}</span>
              <i className="toast-life" aria-hidden="true" />
            </div>
          ))}
        </div>
      </div>
    </AppCtx.Provider>
  );
}

/** Stop the engine (cameras released, nothing recognised) and close, or close the window only. */
/** The power menu, for the Super Admin only: stopping the engine stops the watching for everyone, so it asks for the password again. */
function PowerDialog({ t, onClose, onStopped }: { t: (k: string, v?: Record<string, string | number>) => string; onClose: () => void;
  onStopped: () => void }) {
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState<"" | "quit" | "stay">("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const local = !!parseAddress(getServer())?.loopback;
  const stop = async () => {
    setBusy(true); setError("");
    try {
      await api("/api/system/shutdown", { method: "POST", json: { password } });
      if (ask === "quit" && isDesktop()) { await quit(); return; }
      onStopped(); onClose();
    } catch (e) {
      const code = e instanceof ApiError ? e.code : "";
      setError(t(code === "wrong_password" ? "err.wrong_password" : code === "forbidden" ? "power.no_right" : "err.network"));
    } finally { setBusy(false); }
  };
  if (ask) {
    return (
      <Modal title={t(ask === "quit" ? "power.stop" : "power.stop_stay")} onClose={onClose} footer={<>
        <button className="btn" disabled={busy} onClick={() => { setAsk(""); setPassword(""); setError(""); }}>{t("cancel")}</button>
        <button className="btn primary" disabled={busy || !password} onClick={stop}>
          {busy && <span className="spinner" />}<Icon name="power" size={18} />{t("power.confirm")}
        </button>
      </>}>
        <p className="small mute">{local ? "" : `${t("power.stop_server")} `}{t(ask === "quit" ? "power.stop_hint" : "power.stop_stay_hint")}</p>
        <Field label={t("power.password")}>
          <input className="input" type="password" autoFocus autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && password) stop(); }} />
        </Field>
        {error && <p className="small" role="alert" style={{ color: "var(--signal)" }}>{error}</p>}
      </Modal>
    );
  }
  return (
    <Modal title={t("power.title")} onClose={onClose}>
      <div className="col" style={{ gap: 14 }}>
        {isDesktop() && (
          <div className="col" style={{ gap: 6 }}>
            <button className="btn primary" onClick={() => setAsk("quit")}><Icon name="power" size={18} />{t("power.stop")}</button>
            <span className="tiny mute">{t("power.stop_hint")}</span>
          </div>
        )}
        <div className="col" style={{ gap: 6 }}>
          <button className={isDesktop() ? "btn" : "btn primary"} onClick={() => setAsk("stay")}><Icon name="power" size={18} />{t("power.stop_stay")}</button>
          <span className="tiny mute">{t("power.stop_stay_hint")}</span>
        </div>
        {isDesktop() && (
          <div className="col" style={{ gap: 6 }}>
            <button className="btn" onClick={() => quit()}>{t("power.close")}</button>
            <span className="tiny mute">{t("power.close_hint")}</span>
          </div>
        )}
      </div>
    </Modal>
  );
}

/** The time in the header: a security console is read against the clock. */
function Clock({ lang }: { lang: string }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const id = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(id); }, []);
  const p = (n: number) => String(n).padStart(2, "0");
  void lang;
  return <span className="clock" aria-hidden="true">{p(now.getHours())}:{p(now.getMinutes())}:{p(now.getSeconds())}</span>;
}
