import { useCallback, useEffect, useState } from "react";
import { api, type Role, type User } from "../api";
import { errorText, Field, fullDateTimeOf, Icon, Modal, Switch, useApp } from "../ui";

const ROLES: Role[] = ["superadmin", "admin", "viewer"];
type Draft = Partial<User> & { password?: string };

/** Only rank 1 (Super Admin) ever sees this page; the engine refuses everyone else as well. */
export default function Accounts() {
  const { t, lang, toast, user } = useApp();
  const [list, setList] = useState<User[] | null>(null);
  const [d, setD] = useState<Draft | null>(null);

  const [log, setLog] = useState<{ id: number; ts: string; username: string; action: string; detail: string }[]>([]);
  const load = useCallback(() => {
    api<User[]>("/api/users").then(setList).catch(() => setList([]));
    api<typeof log>("/api/audit?limit=100").then(setLog).catch(() => undefined);
  }, []);
  useEffect(load, [load]);

  const run = async (fn: () => Promise<unknown>) => {
    try { await fn(); setD(null); load(); toast(t("set.saved")); } catch (e) { toast(errorText(e, t), "alert"); }
  };
  const save = () => {
    if (!d) return;
    if (!d.id && (d.password?.length ?? 0) < 8) return toast(t("err.password_short"), "alert");
    if (d.id && d.password && d.password.length < 8) return toast(t("err.password_short"), "alert");
    run(() => d.id
      ? api(`/api/users/${d.id}`, { method: "PATCH", json: { display_name: d.display_name, role: d.role, active: d.active, ...(d.password ? { password: d.password } : {}) } })
      : api("/api/users", { method: "POST", json: { username: d.username, password: d.password, display_name: d.display_name ?? "", role: d.role } }));
  };

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.accounts")}</h1>
        <button className="btn primary" onClick={() => setD({ role: "viewer", active: true })}><Icon name="plus" />{t("acc.add")}</button>
      </div>
      <div className="grid stagger">
        {list?.map((u) => (
          <button key={u.id} className="card glass" onClick={() => setD({ ...u, password: "" })}>
            <span className="avatar">{(u.display_name || u.username).slice(0, 2).toUpperCase()}</span>
            <span className="col grow" style={{ gap: 5 }}>
              <b className="ellipsis">{u.display_name || u.username}{u.id === user.id ? ` (${t("acc.you")})` : ""}</b>
              <span className="small mute mono">@{u.username}</span>
              <span className="row wrap" style={{ gap: 6 }}>
                <span className={`chip ${u.role === "viewer" ? "plain" : ""}`}>{t(`role.${u.role}`)}</span>
                {!u.active && <span className="chip red">{t("st.disabled")}</span>}
              </span>
            </span>
          </button>
        ))}
      </div>

      {log.length > 0 && (
        <section className="glass panel col" style={{ gap: 10 }}>
          <h2 style={{ fontSize: 18 }}>{t("acc.audit")}</h2>
          <div className="col" style={{ gap: 6, maxHeight: 340, overflowY: "auto" }}>
            {log.map((a) => (
              <div key={a.id} className="row small" style={{ gap: 12 }}>
                <span className="mono tiny mute" style={{ flex: "none" }}>{fullDateTimeOf(a.ts, lang)}</span>
                <b style={{ flex: "none" }}>@{a.username}</b>
                <span className="tiny">{auditLabel(a.action, lang)}</span>
                <span className="tiny mute ellipsis">{a.detail}</span>
              </div>
            ))}
          </div>
        </section>
      )}
      {d && (
        <Modal title={d.id ? t("acc.edit") : t("acc.add")} onClose={() => setD(null)} footer={<>
          {d.id && d.id !== user.id && <button className="btn danger" onClick={() => confirm(t("acc.delete_confirm")) && run(() => api(`/api/users/${d.id}`, { method: "DELETE" }))}><Icon name="trash" size={18} />{t("delete")}</button>}
          <span className="grow" />
          <button className="btn" onClick={() => setD(null)}>{t("cancel")}</button>
          <button className="btn primary" disabled={!d.id && !(d.username && d.username.length >= 3)} onClick={save}>{t("save")}</button>
        </>}>
          <div className="form-grid">
            <Field label={t("auth.display_name")}><input className="input" value={d.display_name ?? ""} onChange={(e) => setD({ ...d, display_name: e.target.value })} /></Field>
            <Field label={t("auth.username")}>
              <input className="input mono" disabled={!!d.id} autoComplete="off" value={d.username ?? ""} onChange={(e) => setD({ ...d, username: e.target.value })} />
            </Field>
          </div>
          <Field label={d.id ? t("acc.new_password") : t("auth.password")} hint={t("err.password_short")}>
            <input className="input" type="password" autoComplete="new-password" value={d.password ?? ""} onChange={(e) => setD({ ...d, password: e.target.value })} />
          </Field>
          <div className="col" style={{ gap: 8 }}>
            <span className="small mute" style={{ fontWeight: 500 }}>{t("acc.role")}</span>
            <div className="row wrap">
              {ROLES.map((r) => (
                <button key={r} type="button" className="profile-card" aria-pressed={d.role === r} onClick={() => setD({ ...d, role: r })}>
                  <b>{t(`role.${r}`)}</b><span className="tiny mute">{t(`roledesc.${r}`)}</span>
                </button>
              ))}
            </div>
          </div>
          {d.id && <Switch label={t("acc.active")} checked={d.active ?? true} onChange={(v) => setD({ ...d, active: v })} />}
        </Modal>
      )}
    </>
  );
}

const AUDIT: Record<string, [string, string, string]> = {
  // action: [English, Turkish, Turkmen]
  "login": ["Signed in", "Giriş yaptı", "Ulgama girdi"],
  "password.change": ["Changed password", "Şifre değiştirdi", "Açar sözüni üýtgetdi"],
  "user.create": ["Added account", "Hesap ekledi", "Hasap döretdi"],
  "user.update": ["Changed account", "Hesabı değiştirdi", "Hasaby üýtgetdi"],
  "user.delete": ["Deleted account", "Hesabı sildi", "Hasaby pozdy"],
  "person.create": ["Added person", "Kişi ekledi", "Adam goşdy"],
  "person.update": ["Changed person", "Kişiyi değiştirdi", "Adamy üýtgetdi"],
  "person.delete": ["Deleted person", "Kişiyi sildi", "Adamy pozdy"],
  "sample.add": ["Added photo", "Fotoğraf ekledi", "Surat goşdy"],
  "sample.delete": ["Deleted photo", "Fotoğrafı sildi", "Suraty pozdy"],
  "camera.create": ["Added camera", "Kamera ekledi", "Kamera goşdy"],
  "camera.update": ["Changed camera", "Kamerayı değiştirdi", "Kamerany üýtgetdi"],
  "camera.delete": ["Deleted camera", "Kamerayı sildi", "Kamerany pozdy"],
  "zone.create": ["Added zone", "Bölge ekledi", "Zolak goşdy"],
  "zone.update": ["Changed zone", "Bölgeyi değiştirdi", "Zolagy üýtgetdi"],
  "zone.delete": ["Deleted zone", "Bölgeyi sildi", "Zolagy pozdy"],
  "event.ack": ["Handled alert", "Uyarıyla ilgilendi", "Duýduryşa seretdi"],
  "shift.create": ["Added shift", "Vardiya ekledi", "Smena goşdy"],
  "shift.update": ["Changed shift", "Vardiyayı değiştirdi", "Smenany üýtgetdi"],
  "shift.delete": ["Deleted shift", "Vardiyayı sildi", "Smenany pozdy"],
  "attendance.edit": ["Edited attendance", "Devamı düzeltti", "Gatnawy düzetdi"],
  "attendance.reset": ["Reset attendance", "Devamı sıfırladı", "Gatnawy yzyna gaýtardy"],
  "settings.update": ["Changed settings", "Ayarları değiştirdi", "Sazlamalary üýtgetdi"],
  "system.autostart": ["Changed starting with Windows", "Windows ile başlatmayı değiştirdi", "Windows bilen başlamagy üýtgetdi"],
  "system.shutdown": ["Stopped the engine", "Motoru durdurdu", "Hereketlendirijini saklady"],
  "system.shutdown_refused": ["Wrong password to stop the engine", "Motoru durdurmak için yanlış şifre", "Hereketlendirijini saklamak üçin nädogry açar söz"],
};
function auditLabel(action: string, lang: string): string {
  const row = AUDIT[action];
  if (!row) return action;
  return lang === "tk" ? row[2] : lang === "tr" ? row[1] : row[0];
}
