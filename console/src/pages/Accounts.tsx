import { useCallback, useEffect, useState } from "react";
import { api, type Role, type User } from "../api";
import { errorText, Field, Icon, Modal, Switch, useApp } from "../ui";

const ROLES: Role[] = ["superadmin", "admin", "viewer"];
type Draft = Partial<User> & { password?: string };

/** Only rank 1 (Super Admin) ever sees this page; the engine refuses everyone else as well. */
export default function Accounts() {
  const { t, toast, user } = useApp();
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
                <span className="mono tiny mute" style={{ flex: "none" }}>{new Date(a.ts).toLocaleString()}</span>
                <b style={{ flex: "none" }}>@{a.username}</b>
                <span className="mono tiny">{a.action}</span>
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
