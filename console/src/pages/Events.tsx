import { useCallback, useEffect, useState } from "react";
import { api, type Ev } from "../api";
import { dateTimeOf, errorText, Icon, Modal, SecureImg, Seg, useApp } from "../ui";

const CHIP: Record<string, string> = { recognized: "", unknown: "warn", alert: "red" };

export default function Events({ fresh }: { fresh: number }) {
  const { t, lang, can, toast, go } = useApp();
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");  // "": everything, "open": nobody has dealt with it yet, "done": dealt with
  const [list, setList] = useState<Ev[] | null>(null);
  const [open, setOpen] = useState<Ev | null>(null);
  const [more, setMore] = useState(true);

  const load = useCallback(() => {
    api<Ev[]>(`/api/events?limit=100&kind=${kind}&status=${status}`).then((r) => { setList(r); setMore(r.length === 100); }).catch(() => setList([]));
  }, [kind, status]);
  useEffect(load, [load]);
  // A new event is put on top of the list; older pages that were already loaded stay where they are.
  useEffect(() => {
    if (!fresh) return;
    api<Ev[]>(`/api/events?limit=30&kind=${kind}&status=${status}`).then((r) => setList((prev) => {
      if (!prev) return r;
      const have = new Set(prev.map((e) => e.id));
      return [...r.filter((e) => !have.has(e.id)), ...prev];
    })).catch(() => undefined);
  }, [fresh, kind, status]);

  const older = () => {
    const last = list?.[list.length - 1];
    if (!last) return;
    api<Ev[]>(`/api/events?limit=100&kind=${kind}&status=${status}&before=${last.id}`).then((r) => { setList([...(list ?? []), ...r]); setMore(r.length === 100); }).catch(() => undefined);
  };
  const ack = async () => {
    if (!open) return;
    try {
      const r = await api<Ev>(`/api/events/${open.id}/ack`, { method: "POST" });
      setOpen(r);
      // Under "waiting" a handled event leaves the list; elsewhere it shows its new state.
      setList((x) => (status === "open" ? x?.filter((e) => e.id !== r.id) : x?.map((e) => (e.id === r.id ? r : e))) ?? null);
    } catch (e) { toast(errorText(e, t), "alert"); }
  };
  const who = (e: Ev) => e.person_name || t("live.unknown_person");

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.events")}</h1>
        <div className="row wrap" style={{ gap: 10, justifyContent: "flex-end" }}>
          <Seg value={status} label={t("ev.status")} onChange={(v) => { setStatus(v); if (v && kind === "recognized") setKind(""); }} options={[
            { value: "", label: t("ev.all") }, { value: "open", label: t("ev.open") }, { value: "done", label: t("ev.done") }]} />
          <Seg value={kind} onChange={setKind} label={t("ev.type")} options={[
            { value: "", label: t("ev.all") }, ...(status ? [] : [{ value: "recognized", label: t("ev.recognized") }]),
            { value: "unknown", label: t("ev.unknown") }, { value: "alert", label: t("ev.alert") }]} />
        </div>
      </div>
      <section className="glass panel pop" style={{ padding: 10 }}>
        {list && list.length === 0 ? <p className="empty">{t(status === "open" ? "ev.empty_open" : "ev.empty")}</p> : (
          <div className="scroll-x">
            <table className="table">
              <thead><tr><th>{t("ev.time")}</th><th>{t("ev.type")}</th><th>{t("ev.person")}</th><th>{t("live.camera")}</th><th>{t("live.confidence")}</th><th>{t("ev.status")}</th></tr></thead>
              <tbody>
                {list?.map((e) => (
                  <tr key={e.id} className="click" tabIndex={0} onClick={() => setOpen(e)} onKeyDown={(k) => k.key === "Enter" && setOpen(e)}>
                    <td className="mono small">{dateTimeOf(e.ts, lang)}</td>
                    <td><span className={`chip ${CHIP[e.kind]}`}>{e.kind === "alert" ? t(`rule.${e.rule}`) : t(`ev.${e.kind}`)}</span></td>
                    <td style={{ fontWeight: 600 }}>{who(e)}</td>
                    <td className="mute">{e.camera_name}{e.zone_name ? ` · ${e.zone_name}` : ""}</td>
                    <td className="mono">{e.person_id ? `${Math.round(e.score * 100)}%` : "–"}</td>
                    <td>{e.kind === "recognized" ? <span className="mute">–</span> : e.ack_by
                      ? <span className="chip plain" title={t("ev.acked", { name: e.ack_by })}><Icon name="check" size={14} />{t("ev.done_one")}</span>
                      : <span className="chip warn">{t("ev.open_one")}</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {more && list && list.length > 0 && <div className="row" style={{ justifyContent: "center", padding: 10 }}><button className="btn" onClick={older}>{t("ev.more")}</button></div>}
      </section>

      {open && (
        <Modal title={who(open)} onClose={() => setOpen(null)} footer={<>
          {open.person_id && <button className="btn" onClick={() => go("people", { open: open.person_id })}>{t("live.open_profile")}</button>}
          {open.ack_by ? <span className="chip plain">{t("ev.acked", { name: open.ack_by })}</span>
            : can("admin") && open.kind !== "recognized" && <button className="btn primary" onClick={ack}>{t("ev.ack")}</button>}
        </>}>
          <div className="row wrap">
            <span className={`chip ${CHIP[open.kind]}`}>{open.kind === "alert" ? t(`rule.${open.rule}`) : t(`ev.${open.kind}`)}</span>
            <span className="small mute mono">{dateTimeOf(open.ts, lang)}</span>
            <span className="small mute">{open.camera_name}{open.zone_name ? ` · ${open.zone_name}` : ""}</span>
          </div>
          {open.has_snapshot
            ? <SecureImg path={`/api/events/${open.id}/snapshot.jpg`} alt="" className="snapshot" />
            : <p className="empty">{t("ev.no_snapshot")}</p>}
        </Modal>
      )}
    </>
  );
}
