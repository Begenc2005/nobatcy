import { useCallback, useEffect, useState } from "react";
import { api, getServer, setServer, type EngineInfo, type Settings } from "../api";
import { LANG_NAMES, LANGS, type Lang } from "../i18n";
import { errorText, Field, Icon, Seg, Select, Switch, useApp } from "../ui";
import LicenseBox from "./License";

const PROFILES = ["auto", "cpu", "light", "balanced", "ultra"];
type Rec = Settings["recognition"];

function Slider({ label, hint, value, rec, recLabel, min, max, step, pct, onChange, disabled }: {
  label: string; hint: string; value: number; rec?: number; recLabel: string; min: number; max: number; step: number; pct?: boolean;
  onChange: (v: number) => void; disabled: boolean;
}) {
  const show = (v: number) => (pct ? `${Math.round(v * 100)}%` : String(v));
  const off = rec !== undefined && Math.abs(rec - value) > step / 2;
  return (
    <label className="col setting" style={{ gap: 6, fontSize: 14 }}>
      <span className="row between" style={{ alignItems: "baseline" }}><b style={{ fontWeight: 600 }}>{label}</b><b className="mono">{show(value)}</b></span>
      <input type="range" min={min} max={max} step={step} value={value} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))} />
      <span className="small mute" style={{ lineHeight: 1.45 }}>{hint}</span>
      {rec !== undefined && (
        <span className={`tiny ${off ? "" : "mute"}`} style={off ? { color: "var(--signal)", fontWeight: 600 } : undefined}>
          {recLabel}: {show(rec)}
        </span>
      )}
    </label>
  );
}

export default function SettingsPage({ theme, setTheme, setLang, onServerChange }: {
  theme: string; setTheme: (t: string) => void; setLang: (l: Lang) => void; onServerChange: () => void;
}) {
  const { t, lang, can, toast, settings, reloadSettings, go, user } = useApp();
  const edit = can("admin");
  // Each rank sees only what it may change: a viewer its own preferences, an admin also the engine, the super admin also the licence.
  const tabs = user.role === "superadmin" ? ["general", "recognition", "engine", "license"] : edit ? ["general", "recognition", "engine"] : ["general"];
  const [tab, setTab] = useState(() => {
    try { const x = sessionStorage.getItem("fr.tab"); sessionStorage.removeItem("fr.tab"); return x && tabs.includes(x) ? x : "general"; } catch { return "general"; }
  });
  const [defaults, setDefaults] = useState<Settings | null>(null);
  useEffect(() => { if (edit) api<Settings>("/api/settings/defaults").then(setDefaults).catch(() => undefined); }, [edit]);
  const [tls, setTls] = useState<{ enabled: boolean; fingerprint?: string } | null>(null);
  useEffect(() => { api<{ enabled: boolean; fingerprint?: string }>("/api/tls").then(setTls).catch(() => undefined); }, []);
  const [autostart, setAutostart] = useState<boolean | null>(null);
  useEffect(() => {
    if (user.role === "superadmin") api<{ enabled: boolean }>("/api/system/autostart").then((r) => setAutostart(r.enabled)).catch(() => undefined);
  }, [user.role]);
  const [s, setS] = useState<Settings | null>(settings);
  const [eng, setEng] = useState<EngineInfo | null>(null);
  const [pairs, setPairs] = useState<{ a: number; a_name: string; b: number; b_name: string; similarity: number }[] | null>(null);
  const [server, setServerInput] = useState(getServer());
  const [reader, setReader] = useState<{ ports: { port: string; name: string }[]; serial: { state: string; error: string }; folder: { state: string; error: string } } | null>(null);
  const [pw, setPw] = useState({ current: "", next: "" });
  const loadReader = useCallback(() => { if (edit) api<typeof reader>("/api/passport/status").then(setReader).catch(() => undefined); }, [edit]);
  useEffect(() => {
    if (tab !== "general") return;
    loadReader();
    const timer = setInterval(loadReader, 4000);
    return () => clearInterval(timer);
  }, [tab, loadReader]);
  const changePassword = async () => {
    if (pw.next.length < 8) return toast(t("err.password_short"), "alert");
    try { await api("/api/me/password", { method: "POST", json: { current: pw.current, new: pw.next } }); setPw({ current: "", next: "" }); toast(t("set.saved")); }
    catch (e) { toast(errorText(e, t), "alert"); }
  };
  const readerChip = (x?: { state: string; error: string }) => x && x.state !== "off" && (
    <span className={`chip ${x.state === "open" ? "" : "warn"}`} title={x.error}>{t(x.state === "open" ? "st.reader_open" : "st.reader_error")}</span>);

  useEffect(() => { if (settings && !s) setS(settings); }, [settings, s]);
  const loadEngine = useCallback(() => {
    api<EngineInfo>("/api/engine").then(setEng).catch(() => undefined);
    if (edit) api<typeof pairs>("/api/engine/gallery-check").then(setPairs).catch(() => undefined);
  }, [edit]);
  useEffect(() => {
    if (tab !== "engine") return;
    loadEngine();
    const timer = setInterval(loadEngine, 3000);
    return () => clearInterval(timer);
  }, [tab, loadEngine]);

  const save = async (next: Settings) => {
    setS(next);
    try { await api("/api/settings", { method: "PUT", json: next }); reloadSettings(); toast(t("set.saved")); loadEngine(); }
    catch (e) { toast(errorText(e, t), "alert"); }
  };
  const rec = (k: keyof Rec, v: number | boolean) => s && setS({ ...s, recognition: { ...s.recognition, [k]: v } });

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.settings")}</h1>
        {tabs.length > 1 && <Seg value={tab} onChange={setTab} options={tabs.map((x) => ({ value: x, label: t(`set.${x}`) }))} />}
      </div>

      {tab === "general" && s && (
        <div className="bento stagger">
          <section className="glass panel col" style={{ flex: "1 1 340px" }}>
            <Field plain label={t("set.language")}>
              <Select label={t("set.language")} value={lang} onChange={setLang} options={LANGS.map((l) => ({ value: l, label: LANG_NAMES[l] }))} />
            </Field>
            <div className="col" style={{ gap: 8 }}>
              <span className="small mute" style={{ fontWeight: 500 }}>{t("set.theme")}</span>
              <Seg value={theme} onChange={setTheme} options={[{ value: "light", label: t("set.light") }, { value: "dark", label: t("set.dark") }]} />
            </div>
            <Field label={t("set.server")} hint={t("auth.server_hint")}>
              <input className="input mono" value={server} onChange={(e) => setServerInput(e.target.value)} />
            </Field>
            {server !== getServer() && <button className="btn" onClick={() => { setServer(server); onServerChange(); }}>{t("connect")}</button>}
            {tls?.enabled && tls.fingerprint && (
              <div className="col" style={{ gap: 6 }}>
                <span className="small mute" style={{ fontWeight: 500 }}>{t("set.tls")}</span>
                <code className="mono tiny selectable" style={{ wordBreak: "break-all" }}>{tls.fingerprint}</code>
                <span className="tiny mute">{t("set.tls_hint")}</span>
              </div>
            )}
          </section>
          {edit && <section className="glass panel col" style={{ flex: "1 1 340px" }}>
            <div className="col" style={{ gap: 8 }}>
              <span className="small mute" style={{ fontWeight: 500 }}>{t("set.site_mode")}</span>
              <div className="row wrap" style={{ gap: 10 }}>
                <span className="chip">{t(`mode.${s.site_mode}`)}</span>
                <span className="small">{t(`modedesc.${s.site_mode}`)}</span>
              </div>
              <span className="tiny mute">{t("set.mode_locked")}</span>
            </div>
            <Switch label={t("set.alert_sound")} checked={s.rules.alert_sound} disabled={!edit} onChange={(v) => save({ ...s, rules: { ...s.rules, alert_sound: v } })} />
            <Switch label={t("set.alert_unknown")} checked={s.rules.alert_unknown_everywhere} disabled={!edit} onChange={(v) => save({ ...s, rules: { ...s.rules, alert_unknown_everywhere: v } })} />
            <Field label={t("set.unidentified_seconds")}>
              <input className="input mono" type="number" min={0.5} max={60} step={0.5} disabled={!edit} value={s.rules.unidentified_alert_seconds ?? 3}
                onChange={(e) => setS({ ...s, rules: { ...s.rules, unidentified_alert_seconds: Math.min(60, Math.max(0.5, Number(e.target.value) || 3)) } })}
                onBlur={() => edit && save(s)} />
              <span className="tiny mute">{t("set.unidentified_hint")}</span>
            </Field>
            <Field label={t("set.retention")}>
              <input className="input mono" type="number" min={1} max={3650} disabled={!edit} value={s.storage?.retention_days ?? 30}
                onChange={(e) => setS({ ...s, storage: { retention_days: Number(e.target.value) || 30 } })}
                onBlur={() => edit && save(s)} />
            </Field>
          </section>}
          {edit && s.site_mode === "market" && s.market && (
            <section className="glass panel col" style={{ flex: "1 1 340px" }}>
              <h2 style={{ fontSize: 18 }}>{t("set.market")}</h2>
              <Switch label={t("set.exit_rule")} checked={s.market.exit_rule} disabled={!edit} onChange={(v) => save({ ...s, market: { ...s.market, exit_rule: v } })} />
              <Field label={t("set.visit_minutes")}>
                <input className="input mono" type="number" min={10} max={1440} disabled={!edit} value={s.market.visit_minutes}
                  onChange={(e) => setS({ ...s, market: { ...s.market, visit_minutes: Number(e.target.value) || 180 } })} onBlur={() => edit && save(s)} />
              </Field>
              <Switch label={t("set.gesture")} checked={s.market.gesture} disabled={!edit} onChange={(v) => save({ ...s, market: { ...s.market, gesture: v } })} />
              <div className="col" style={{ gap: 8 }}>
                <span className="small mute" style={{ fontWeight: 500 }}>{t("set.gesture_sens")}</span>
                <Seg value={s.market.gesture_sensitivity} onChange={(v) => edit && save({ ...s, market: { ...s.market, gesture_sensitivity: v } })}
                  options={["low", "medium", "high"].map((x) => ({ value: x, label: t(`sens.${x}`) }))} />
                <span className="tiny mute">{t("set.gesture_hint")}</span>
              </div>
            </section>
          )}
          {edit && s.passport && (
            <section className="glass panel col" style={{ flex: "1 1 340px" }}>
              <h2 style={{ fontSize: 18 }}>{t("set.passport")}</h2>
              <p className="small mute">{t("set.reader_keyboard")}</p>
              <Field plain label={t("set.serial_port")}>
                <div className="row">
                  <div className="grow">
                    <Select label={t("set.serial_port")} value={s.passport.serial_port} onChange={(v) => save({ ...s, passport: { ...s.passport, serial_port: v } })}
                      options={[{ value: "", label: t("set.serial_none") },
                        ...(reader?.ports ?? []).map((p) => ({ value: p.port, label: p.name === p.port ? p.port : `${p.port} · ${p.name}` })),
                        ...(s.passport.serial_port && !(reader?.ports ?? []).some((p) => p.port === s.passport.serial_port) ? [{ value: s.passport.serial_port, label: s.passport.serial_port }] : [])]} />
                  </div>
                  {readerChip(reader?.serial)}
                </div>
              </Field>
              {s.passport.serial_port && (
                <Field plain label={t("set.serial_baud")}>
                  <Select label={t("set.serial_baud")} value={s.passport.serial_baud} onChange={(v) => save({ ...s, passport: { ...s.passport, serial_baud: v } })}
                    options={[9600, 19200, 38400, 57600, 115200].map((b) => ({ value: b, label: String(b) }))} />
                </Field>
              )}
              <Field label={t("set.watch_folder")} hint={t("set.watch_folder_hint")}>
                <input className="input mono" value={s.passport.watch_folder} onChange={(e) => setS({ ...s, passport: { ...s.passport, watch_folder: e.target.value } })}
                  onBlur={() => save(s)} />
              </Field>
              <div className="row">{readerChip(reader?.folder)}</div>
            </section>
          )}
          <section className="glass panel col" style={{ flex: "1 1 340px" }}>
            <h2 style={{ fontSize: 18 }}>{t("set.password")}</h2>
            <Field label={t("set.password_current")}>
              <input className="input" type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} />
            </Field>
            <Field label={t("set.password_new")} hint={t("err.password_short")}>
              <input className="input" type="password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} />
            </Field>
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary" disabled={!pw.current || !pw.next} onClick={changePassword}>{t("save")}</button>
            </div>
          </section>
        </div>
      )}

      {tab === "license" && user.role === "superadmin" && (
        <section className="glass panel col" style={{ maxWidth: 720 }}>
          <h2 style={{ fontSize: 18 }}>{t("lic.title")}</h2>
          <LicenseBox t={t} canInstall={user.role === "superadmin"} />
        </section>
      )}
      {tab === "recognition" && s && edit && (
        <section className="glass panel col pop" style={{ gap: 20 }}>
          <div className="row between wrap" style={{ gap: 12 }}>
            <p className="small mute" style={{ maxWidth: 760, lineHeight: 1.5 }}>{t("thr.intro")}</p>
            {defaults && (
              <button className="btn" onClick={() => setS({ ...s, detection: defaults.detection, recognition: defaults.recognition })}>
                <Icon name="refresh" size={18} />{t("thr.reset")}
              </button>
            )}
          </div>
          <h3 className="set-group">{t("thr.g_detect")}</h3>
          <div className="form-grid wide-grid">
            <Slider label={t("thr.person_conf")} hint={t("thr.person_conf_h")} rec={defaults?.detection.person_conf} recLabel={t("thr.recommended")} pct min={0.2} max={0.9} step={0.01} value={s.detection.person_conf} disabled={!edit}
              onChange={(v) => setS({ ...s, detection: { ...s.detection, person_conf: v } })} />
            <Slider label={t("thr.quality_min")} hint={t("thr.quality_min_h")} rec={defaults?.recognition.quality_min} recLabel={t("thr.recommended")} pct min={0.1} max={0.8} step={0.01} value={s.recognition.quality_min} disabled={!edit} onChange={(v) => rec("quality_min", v)} />
          </div>
          <h3 className="set-group">{t("thr.g_known")}</h3>
          <div className="form-grid wide-grid">
            <Slider label={t("thr.accept")} hint={t("thr.accept_h")} rec={defaults?.recognition.accept_similarity} recLabel={t("thr.recommended")} pct min={0.2} max={0.8} step={0.01} value={s.recognition.accept_similarity} disabled={!edit} onChange={(v) => rec("accept_similarity", v)} />
            <Slider label={t("thr.margin")} hint={t("thr.margin_h")} rec={defaults?.recognition.margin} recLabel={t("thr.recommended")} pct min={0} max={0.3} step={0.01} value={s.recognition.margin} disabled={!edit} onChange={(v) => rec("margin", v)} />
            <Slider label={t("thr.min_good_frames")} hint={t("thr.min_good_frames_h")} rec={defaults?.recognition.min_good_frames} recLabel={t("thr.recommended")} min={1} max={10} step={1} value={s.recognition.min_good_frames} disabled={!edit} onChange={(v) => rec("min_good_frames", v)} />
            <Slider label={t("thr.recheck")} hint={t("thr.recheck_h")} rec={defaults?.recognition.recheck_seconds} recLabel={t("thr.recommended")} min={0.5} max={10} step={0.5} value={s.recognition.recheck_seconds} disabled={!edit} onChange={(v) => rec("recheck_seconds", v)} />
            <Slider label={t("thr.fusion")} hint={t("thr.fusion_h")} rec={defaults?.recognition.fusion_lvface} recLabel={t("thr.recommended")} pct min={0} max={1} step={0.05} value={s.recognition.fusion_lvface} disabled={!edit} onChange={(v) => rec("fusion_lvface", v)} />
          </div>
          <h3 className="set-group">{t("thr.g_unknown")}</h3>
          <div className="form-grid wide-grid">
            <Slider label={t("thr.unknown_sim")} hint={t("thr.unknown_sim_h")} rec={defaults?.recognition.unknown_similarity} recLabel={t("thr.recommended")} pct min={0.05} max={0.5} step={0.01} value={s.recognition.unknown_similarity} disabled={!edit} onChange={(v) => rec("unknown_similarity", v)} />
            <Slider label={t("thr.unknown_frames")} hint={t("thr.unknown_frames_h")} rec={defaults?.recognition.unknown_frames} recLabel={t("thr.recommended")} min={2} max={20} step={1} value={s.recognition.unknown_frames} disabled={!edit} onChange={(v) => rec("unknown_frames", v)} />
          </div>
          <h3 className="set-group">{t("thr.g_events")}</h3>
          <div className="form-grid wide-grid">
            <Slider label={t("thr.cooldown")} hint={t("thr.cooldown_h")} rec={defaults?.recognition.event_cooldown_seconds} recLabel={t("thr.recommended")} min={0} max={600} step={10} value={s.recognition.event_cooldown_seconds} disabled={!edit} onChange={(v) => rec("event_cooldown_seconds", v)} />
          </div>
          <div className="col" style={{ gap: 6 }}>
            <Switch label={t("thr.liveness")} checked={s.recognition.liveness_on_enroll} disabled={!edit} onChange={(v) => rec("liveness_on_enroll", v)} />
            <span className="small mute" style={{ lineHeight: 1.45 }}>{t("thr.liveness_h")}</span>
          </div>
          <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn primary" onClick={() => save(s)}>{t("save")}</button></div>
        </section>
      )}

      {tab === "engine" && s && edit && (
        <div className="col stagger" style={{ gap: 16 }}>
          {user.role === "superadmin" && autostart !== null && (
            <section className="glass panel col">
              <h2 style={{ fontSize: 18 }}>{t("set.autostart_title")}</h2>
              <Switch label={t("set.autostart")} checked={autostart} onChange={(v) => {
                setAutostart(v);
                api<{ enabled: boolean }>("/api/system/autostart", { method: "PUT", json: { enabled: v } })
                  .then((r) => { setAutostart(r.enabled); toast(t("set.saved")); })
                  .catch((e) => { setAutostart(!v); toast(errorText(e, t), "alert"); });
              }} />
              <span className="tiny mute">{t("set.autostart_hint")}</span>
            </section>
          )}
          <section className="glass panel col">
            <div className="row between wrap">
              <h2 style={{ fontSize: 18 }}>{t("eng.profile")}</h2>
              {eng && <span className="chip">{t("eng.active", { p: t(`prof.${eng.active_profile}`) })}</span>}
            </div>
            <div className="row wrap">
              {PROFILES.map((p) => (
                <button key={p} className="profile-card" disabled={!edit} aria-pressed={s.profile === p} onClick={() => save({ ...s, profile: p })}>
                  <b>{t(`prof.${p}`)}</b><span className="tiny mute">{t(`profdesc.${p}`)}</span>
                </button>
              ))}
            </div>
            {eng?.error === "models_missing" && <p style={{ color: "var(--danger)", fontWeight: 600, fontSize: 14 }}>{t("eng.models_missing")}</p>}
            {eng && eng.error && eng.error !== "models_missing" && <p className="mono small" style={{ color: "var(--danger)" }}>{eng.error}</p>}
            {eng?.reembed.running && (
              <div className="col" style={{ gap: 6 }}>
                <span className="small">{t("eng.reembed", { done: eng.reembed.done, total: eng.reembed.total })}</span>
                <div className="meter"><i style={{ width: `${eng.reembed.total ? (100 * eng.reembed.done) / eng.reembed.total : 5}%` }} /></div>
              </div>
            )}
          </section>
          {eng && (
            <div className="bento">
              <section className="glass panel col" style={{ flex: "1 1 320px" }}>
                <h2 style={{ fontSize: 18 }}>{t("eng.hardware")}</h2>
                <dl className="kv">
                  <dt>GPU</dt><dd>{eng.hardware.gpu_name || t("eng.no_gpu")}{eng.hardware.vram_mb ? ` · ${Math.round(eng.hardware.vram_mb / 1024)} GB` : ""}</dd>
                  <dt>CPU</dt><dd>{t("eng.cores", { n: eng.hardware.cores })}</dd>
                  <dt>ONNX Runtime</dt><dd className="mono tiny">{eng.hardware.providers.map((p) => p.replace("ExecutionProvider", "")).join(" · ")}</dd>
                </dl>
                {eng.provider_tests.map((a, k) => (
                  <div key={k} className="tiny mute" style={{ overflowWrap: "anywhere" }}>
                    <b style={{ color: a.ok ? "var(--accent)" : "var(--signal)" }}>
                      {a.provider.replace("ExecutionProvider", "")}: {t(a.ok ? "eng.path_ok" : "eng.path_failed")}
                    </b>{a.detail ? ` · ${a.detail.replace(/\u001b\[[0-9;]*m/g, "").slice(-240)}` : ""}
                  </div>
                ))}
              </section>
              <section className="glass panel col" style={{ flex: "2 1 420px" }}>
                <h2 style={{ fontSize: 18 }}>{t("eng.models")}</h2>
                {[{ label: t("eng.person_model"), m: eng.models.person }, { label: t("eng.face_model"), m: eng.models.face },
                  ...eng.models.recognizers.map((r) => ({ label: t("eng.rec_models"), m: r }))].map(({ label, m }, i) => (
                  <div key={i} className="well col" style={{ padding: "12px 14px", gap: 6 }}>
                    <div className="row between wrap">
                      <span className="small"><b>{label}</b> <span className="mono tiny mute">{m.file ?? "–"}</span></span>
                      {m.provider && <span className="chip mono">{m.provider}</span>}
                    </div>
                    {m.report.filter((a) => !a.ok || a.detail).map((a, k) => (
                      <div key={k} className="tiny mute" style={{ overflowWrap: "anywhere" }}>
                        <b style={{ color: a.ok ? "var(--accent)" : "var(--signal)" }}>
                          {a.provider.replace("ExecutionProvider", "")}: {t(a.ok ? "eng.path_ok" : "eng.path_failed")}
                        </b>{a.detail ? ` · ${a.detail.slice(0, 260)}` : ""}
                      </div>
                    ))}
                  </div>
                ))}
                {eng.nvidia_runtime.dir && (
                  <p className="tiny mute">
                    {t("eng.nvidia_libs")}: {eng.nvidia_runtime.loaded.length} ✓
                    {Object.keys(eng.nvidia_runtime.failed).length > 0 && ` · ${Object.entries(eng.nvidia_runtime.failed).map(([k, v]) => `${k}: ${v}`).join("; ")}`}
                  </p>
                )}
              </section>
            </div>
          )}
          {edit && (
            <section className="glass panel col">
              <h2 style={{ fontSize: 18 }}>{t("eng.gallery_check")}</h2>
              <p className="small mute">{t("eng.gallery_hint")}</p>
              {pairs && pairs.length === 0 && <p className="small">{t("eng.gallery_ok")}</p>}
              {pairs?.map((p) => (
                <div key={`${p.a}-${p.b}`} className="row wrap well" style={{ padding: "10px 14px" }}>
                  <button className="btn round" onClick={() => go("people", { open: p.a })}>{p.a_name}</button>
                  <span className="chip warn mono">{Math.round(p.similarity * 100)}%</span>
                  <button className="btn round" onClick={() => go("people", { open: p.b })}>{p.b_name}</button>
                </div>
              ))}
            </section>
          )}
        </div>
      )}
    </>
  );
}
