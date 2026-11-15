import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type LicenseInfo } from "../api";
import { Icon } from "../ui";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** The licence of the engine: its state, this computer's machine code, and where a new licence is entered. */
export default function LicenseBox({ t, onValid, canInstall = true }: { t: T; onValid?: () => void; canInstall?: boolean }) {
  const [info, setInfo] = useState<LicenseInfo | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const load = useCallback(() => { api<LicenseInfo>("/api/license").then(setInfo).catch(() => undefined); }, []);
  useEffect(() => {
    load();
    const timer = setInterval(load, 20000);
    return () => clearInterval(timer);
  }, [load]);

  const activate = async (token: string) => {
    setError("");
    setBusy(true);
    try {
      const r = await api<LicenseInfo>("/api/license", { method: "POST", json: { token } });
      setInfo(r);
      setText("");
      if (r.state === "valid") onValid?.();
    } catch (e) {
      const code = e instanceof ApiError ? e.code.replace(/^license_/, "") : "";
      const key = `lic.state.${code}`;
      setError(t(key) !== key ? t(key) : t(code === "network" ? "err.network" : "lic.state.invalid"));
    } finally { setBusy(false); }
  };
  const copy = async () => {
    if (!info) return;
    try { await navigator.clipboard.writeText(info.machine_code); } catch { /* the code can still be selected by hand */ }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };
  if (!info) return <p className="mute">{t("loading")}</p>;
  const ok = info.state === "valid";
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="row wrap" style={{ gap: 10 }}>
        <span className={`chip ${ok ? "" : "red"}`}>{t(`lic.state.${info.state}`)}</span>
        {ok && info.days_left !== null && <span className={`chip ${info.warn ? "warn" : "plain"}`}>{t("lic.days", { n: info.days_left })}</span>}
      </div>
      {info.state === "clock" && <p className="small">{t("lic.clock_hint")}</p>}
      {info.customer && (
        <dl className="kv">
          <dt>{t("lic.customer")}</dt><dd><b>{info.customer}</b></dd>
          <dt>{t("lic.until")}</dt><dd><b>{info.expires ?? t("lic.forever")}</b></dd>
          <dt>{t("set.site_mode")}</dt><dd><b>{info.mode === "any" ? "—" : t(`mode.${info.mode}`)}</b></dd>
          <dt>{t("lic.cameras")}</dt><dd><b>{info.cameras || t("lic.unlimited")}</b></dd>
        </dl>
      )}
      <div className="col" style={{ gap: 8 }}>
        <span className="small mute" style={{ fontWeight: 500 }}>{t("lic.code")}</span>
        <div className="row" style={{ gap: 10 }}>
          <code className="input mono grow" style={{ userSelect: "all", fontSize: 13, whiteSpace: "nowrap", overflowX: "auto" }}>{info.machine_code}</code>
          <button type="button" className="btn" onClick={copy}>{copied && <Icon name="check" size={18} />}{t(copied ? "lic.copied" : "lic.copy")}</button>
        </div>
      </div>
      {canInstall ? (
        <>
          <textarea className="input mono" rows={4} spellCheck={false} placeholder={t("lic.paste")} value={text}
            onChange={(e) => setText(e.target.value)} style={{ fontSize: 12, minHeight: 96 }} />
          {error && <p role="alert" style={{ color: "var(--danger)", fontSize: 14, fontWeight: 600 }}>{error}</p>}
          <div className="row" style={{ justifyContent: "flex-end", gap: 10 }}>
            <button type="button" className="btn" disabled={busy} onClick={() => file.current?.click()}><Icon name="upload" size={18} />{t("lic.file")}</button>
            <button type="button" className="btn primary" disabled={busy || text.trim().length < 20} onClick={() => activate(text)}>{t("lic.activate")}</button>
            <input ref={file} type="file" accept=".frlic,.txt,text/plain" hidden
              onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) activate(await f.text()); }} />
          </div>
        </>
      ) : <p className="small mute">{t("lic.ask_admin")}</p>}
    </div>
  );
}
