import { useCallback, useEffect, useState } from "react";
import { api, imageUrl, type AttDay, type AttPerson, type Shift } from "../api";
import { catLabel } from "../site";
import { errorText, Field, Icon, Modal, Select, useApp } from "../ui";

/** Minutes as hours:minutes, "152:30". */
const hm = (m: number) => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
const thisMonth = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };
const shiftMonth = (m: string, by: number) => {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(y, mo - 1 + by, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
};
const WEEK = [0, 1, 2, 3, 4, 5, 6];
const LEAVE = ["", "leave", "sick", "holiday"];

/** Staff attendance: who came when, who left when, and how many hours that makes in a month. */
export default function Staff() {
  const { t, lang, toast, settings } = useApp();
  const [month, setMonth] = useState(thisMonth);
  const [rows, setRows] = useState<AttPerson[] | null>(null);
  const [open, setOpen] = useState<AttPerson | null>(null);
  const [shifts, setShifts] = useState(false);
  const monthName = new Date(`${month}-01T12:00:00`).toLocaleDateString(lang === "tk" ? "tk-TM" : lang, { month: "long", year: "numeric" });

  const load = useCallback(() => {
    api<{ people: AttPerson[] }>(`/api/attendance?month=${month}`).then((r) => setRows(r.people)).catch((e) => { setRows([]); toast(errorText(e, t), "alert"); });
  }, [month, t, toast]);
  useEffect(load, [load]);

  const excel = async () => {
    try {
      const url = await imageUrl(`/api/attendance.xlsx?month=${month}&lang=${lang}`);
      const a = document.createElement("a");
      a.href = url; a.download = `${t("att.file")}-${month}.xlsx`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) { toast(errorText(e, t), "alert"); }
  };

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.staff")}</h1>
        <div className="row wrap">
          <div className="row month-pick glass">
            <button className="btn icon ghost" aria-label={t("att.prev")} onClick={() => setMonth(shiftMonth(month, -1))}><Icon name="left" size={18} /></button>
            <b style={{ minWidth: 150, textAlign: "center", textTransform: "capitalize" }}>{monthName}</b>
            <button className="btn icon ghost" aria-label={t("att.next")} disabled={month >= thisMonth()} onClick={() => setMonth(shiftMonth(month, 1))}><Icon name="right" size={18} /></button>
          </div>
          <button className="btn" onClick={() => setShifts(true)}><Icon name="clock" size={18} />{t("att.shifts")}</button>
          <button className="btn primary" disabled={!rows?.length} onClick={excel}><Icon name="download" size={18} />{t("att.excel")}</button>
        </div>
      </div>
      <p className="small mute" style={{ maxWidth: 900, lineHeight: 1.5 }}>{t("att.intro")}</p>
      <section className="glass panel" style={{ padding: 8 }}>
        {rows && rows.length === 0 ? <p className="empty">{t("att.empty")}</p> : (
          <div className="scroll-x">
            <table className="table">
              <thead><tr>
                <th>{t("people.full_name")}</th><th>{t("att.shift")}</th><th>{t("att.worked")}</th><th>{t("att.expected")}</th>
                <th>{t("att.missing")}</th><th>{t("att.overtime")}</th><th>{t("att.late_days")}</th><th>{t("att.absent_days")}</th>
                <th>{t("att.leave_days")}</th>
              </tr></thead>
              <tbody>
                {rows?.map((r) => (
                  <tr key={r.person_id} className="click" onClick={() => setOpen(r)}>
                    <td><b>{r.name}</b>{r.category !== "staff" && <span className="tiny mute"> · {catLabel(t, settings?.site_mode, r.category)}</span>}</td>
                    <td>{r.shift || <span className="chip warn">{t("att.no_shift")}</span>}</td>
                    <td className="mono">{hm(r.worked)}</td>
                    <td className="mono">{r.shift ? hm(r.expected) : "–"}</td>
                    <td className="mono" style={r.missing ? { color: "var(--danger)", fontWeight: 600 } : undefined}>{r.shift ? hm(r.missing) : "–"}</td>
                    <td className="mono">{hm(r.overtime)}</td>
                    <td className="mono">{r.late_days ? `${r.late_days} (${r.late_min} ${t("att.min")})` : "0"}</td>
                    <td className="mono" style={r.absent_days ? { color: "var(--danger)", fontWeight: 600 } : undefined}>{r.absent_days}</td>
                    <td className="mono">{r.leave_days}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {open && <PersonMonth who={open} month={month} monthName={monthName} onClose={() => setOpen(null)} onChanged={load} />}
      {shifts && <Shifts onClose={() => { setShifts(false); load(); }} />}
    </>
  );
}

function PersonMonth({ who, month, monthName, onClose, onChanged }: {
  who: AttPerson; month: string; monthName: string; onClose: () => void; onChanged: () => void;
}) {
  const { t, lang, toast } = useApp();
  const [days, setDays] = useState<AttDay[] | null>(null);
  const [edit, setEdit] = useState<AttDay | null>(null);
  const load = useCallback(() => {
    api<{ days: AttDay[] }>(`/api/attendance/${who.person_id}?month=${month}`).then((r) => setDays(r.days)).catch((e) => toast(errorText(e, t), "alert"));
  }, [who.person_id, month, t, toast]);
  useEffect(load, [load]);
  const dayName = (d: AttDay) => new Date(`${d.day}T12:00:00`).toLocaleDateString(lang === "tk" ? "tk-TM" : lang, { day: "numeric", weekday: "short" });
  return (
    <Modal wide title={`${who.name} · ${monthName}`} onClose={onClose}>
      <div className="row wrap" style={{ gap: 8 }}>
        <span className="chip plain">{t("att.worked")}: <b className="mono">{hm(who.worked)}</b></span>
        {who.shift && <span className="chip plain">{t("att.expected")}: <b className="mono">{hm(who.expected)}</b></span>}
        {who.shift && <span className={`chip ${who.missing ? "red" : "plain"}`}>{t("att.missing")}: <b className="mono">{hm(who.missing)}</b></span>}
        <span className="chip plain">{t("att.overtime")}: <b className="mono">{hm(who.overtime)}</b></span>
      </div>
      <div className="scroll-x">
        <table className="table">
          <thead><tr>
            <th>{t("att.day")}</th><th>{t("att.arrived")}</th><th>{t("att.left")}</th><th>{t("att.worked")}</th>
            <th>{t("att.missing")}</th><th>{t("ev.status")}</th><th />
          </tr></thead>
          <tbody>
            {days?.map((d) => (
              <tr key={d.day} style={!d.scheduled && !d.first ? { opacity: 0.55 } : undefined}>
                <td style={{ whiteSpace: "nowrap" }}>{dayName(d)}</td>
                <td className="mono">{d.first || "–"}</td>
                <td className="mono">{d.last ? `${d.last}${d.last_next_day ? " +1" : ""}` : "–"}</td>
                <td className="mono">{d.worked ? hm(d.worked) : "–"}</td>
                <td className="mono" style={d.missing ? { color: "var(--danger)" } : undefined}>{d.missing ? hm(d.missing) : "–"}</td>
                <td>
                  <span className="row wrap" style={{ gap: 5 }}>
                    {d.status && <span className="chip">{t(`att.status.${d.status}`)}</span>}
                    {d.absent && <span className="chip red">{t("att.absent")}</span>}
                    {d.late > 0 && <span className="chip warn">{t("att.late", { n: d.late })}</span>}
                    {d.early > 0 && <span className="chip warn">{t("att.early", { n: d.early })}</span>}
                    {d.incomplete && <span className="chip warn">{t("att.incomplete")}</span>}
                    {d.pending && <span className="chip plain">{t("att.pending")}</span>}
                    {d.before_start ? <span className="tiny mute">{t("att.before_start")}</span>
                      : !d.scheduled && !d.status && <span className="tiny mute">{t("att.day_off")}</span>}
                    {d.manual && <span className="chip plain" title={d.note}><Icon name="edit" size={13} />{t("att.manual")}</span>}
                  </span>
                </td>
                <td><button className="btn icon ghost" aria-label={t("att.correct")} title={t("att.correct")} onClick={() => setEdit(d)}><Icon name="edit" size={17} /></button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {edit && <EditDay pid={who.person_id} name={who.name} day={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); load(); onChanged(); }} />}
    </Modal>
  );
}

function EditDay({ pid, name, day, onClose, onSaved }: { pid: number; name: string; day: AttDay; onClose: () => void; onSaved: () => void }) {
  const { t, lang, toast } = useApp();
  const [first, setFirst] = useState(day.first);
  const [last, setLast] = useState(day.last);
  const [status, setStatus] = useState(day.status);
  const [note, setNote] = useState(day.note);
  const [busy, setBusy] = useState(false);
  const send = async (body: object) => {
    setBusy(true);
    try { await api(`/api/attendance/${pid}/${day.day}`, { method: "PUT", json: body }); onSaved(); }
    catch (e) { toast(errorText(e, t), "alert"); }
    finally { setBusy(false); }
  };
  const date = new Date(`${day.day}T12:00:00`).toLocaleDateString(lang === "tk" ? "tk-TM" : lang, { day: "numeric", month: "long", weekday: "long" });
  return (
    <Modal title={`${name} · ${date}`} onClose={onClose} footer={<>
      {(day.manual || day.first) && (
        <button className="btn danger" disabled={busy} onClick={() => confirm(t("att.reset_confirm")) && send({ reset: true })}><Icon name="trash" size={18} />{t("att.reset")}</button>
      )}
      <span className="grow" />
      <button className="btn" onClick={onClose}>{t("cancel")}</button>
      <button className="btn primary" disabled={busy || (!!last && !first)} onClick={() => send({ first: status ? "" : first, last: status ? "" : last, status, note })}>{t("save")}</button>
    </>}>
      <Field plain label={t("ev.status")}>
        <Select label={t("ev.status")} value={status} onChange={setStatus}
          options={LEAVE.map((s) => ({ value: s, label: t(s ? `att.status.${s}` : "att.status.work") }))} />
      </Field>
      {!status && (
        <div className="form-grid">
          <Field label={t("att.arrived")}><input className="input mono" type="time" value={first} onChange={(e) => setFirst(e.target.value)} /></Field>
          <Field label={t("att.left")} hint={t("att.left_hint")}><input className="input mono" type="time" value={last} onChange={(e) => setLast(e.target.value)} /></Field>
        </div>
      )}
      <Field label={t("att.note")}><input className="input" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <p className="tiny mute">{t("att.edit_hint")}</p>
    </Modal>
  );
}

const blankShift = (): Partial<Shift> => ({ name: "", start: "09:00", end: "18:00", days: "1111100", grace_min: 10, break_min: 60 });

function Shifts({ onClose }: { onClose: () => void }) {
  const { t, lang, toast } = useApp();
  const [list, setList] = useState<Shift[] | null>(null);
  const [cur, setCur] = useState<Partial<Shift> | null>(null);
  const load = useCallback(() => { api<Shift[]>("/api/shifts").then(setList).catch(() => setList([])); }, []);
  useEffect(load, [load]);
  const wd = (i: number) => new Date(2024, 0, 1 + i).toLocaleDateString(lang === "tk" ? "tk-TM" : lang, { weekday: "short" });  // 1 Jan 2024 was a Monday
  const save = async () => {
    if (!cur) return;
    try {
      await api(cur.id ? `/api/shifts/${cur.id}` : "/api/shifts", { method: cur.id ? "PUT" : "POST", json: cur });
      setCur(null); load();
    } catch (e) { toast(errorText(e, t), "alert"); }
  };
  const remove = async (x: Shift) => {
    if (!confirm(t("att.shift_delete_confirm", { name: x.name }))) return;
    try { await api(`/api/shifts/${x.id}`, { method: "DELETE" }); load(); } catch (e) { toast(errorText(e, t), "alert"); }
  };
  if (cur) {
    const night = cur.start && cur.end && cur.end <= cur.start;
    return (
      <Modal title={cur.id ? cur.name || t("att.shift") : t("att.shift_add")} onClose={() => setCur(null)} footer={<>
        <span className="grow" />
        <button className="btn" onClick={() => setCur(null)}>{t("cancel")}</button>
        <button className="btn primary" disabled={!cur.name?.trim() || !cur.start || !cur.end || !cur.days?.includes("1")} onClick={save}>{t("save")}</button>
      </>}>
        <Field label={t("name")}><input className="input" maxLength={60} placeholder={t("att.shift_name_hint")} value={cur.name ?? ""} onChange={(e) => setCur({ ...cur, name: e.target.value })} /></Field>
        <div className="form-grid">
          <Field label={t("att.start")}><input className="input mono" type="time" value={cur.start ?? ""} onChange={(e) => setCur({ ...cur, start: e.target.value })} /></Field>
          <Field label={t("att.end")} hint={night ? t("att.night") : undefined}><input className="input mono" type="time" value={cur.end ?? ""} onChange={(e) => setCur({ ...cur, end: e.target.value })} /></Field>
          <Field label={t("att.grace")} hint={t("att.grace_hint")}><input className="input mono" type="number" min={0} max={240} value={cur.grace_min ?? 0} onChange={(e) => setCur({ ...cur, grace_min: Number(e.target.value) })} /></Field>
          <Field label={t("att.break")} hint={t("att.break_hint")}><input className="input mono" type="number" min={0} max={600} value={cur.break_min ?? 0} onChange={(e) => setCur({ ...cur, break_min: Number(e.target.value) })} /></Field>
        </div>
        <div className="col" style={{ gap: 8 }}>
          <span className="small mute" style={{ fontWeight: 500 }}>{t("att.workdays")}</span>
          <div className="row wrap" style={{ gap: 6 }}>
            {WEEK.map((i) => {
              const on = cur.days?.[i] === "1";
              return (
                <button key={i} type="button" className={`btn round${on ? " primary" : ""}`} aria-pressed={on} style={{ minWidth: 64, textTransform: "capitalize" }}
                  onClick={() => { const d = (cur.days ?? "0000000").split(""); d[i] = on ? "0" : "1"; setCur({ ...cur, days: d.join("") }); }}>{wd(i)}</button>
              );
            })}
          </div>
        </div>
      </Modal>
    );
  }
  return (
    <Modal title={t("att.shifts")} onClose={onClose} footer={<>
      <span className="grow" />
      <button className="btn primary" onClick={() => setCur(blankShift())}><Icon name="plus" size={18} />{t("att.shift_add")}</button>
    </>}>
      <p className="small mute" style={{ lineHeight: 1.5 }}>{t("att.shifts_hint")}</p>
      {list && list.length === 0 && <p className="empty">{t("att.no_shifts")}</p>}
      <div className="col" style={{ gap: 10 }}>
        {list?.map((x) => (
          <div key={x.id} className="row well" style={{ padding: "12px 14px", gap: 12 }}>
            <div className="col grow" style={{ gap: 3 }}>
              <b>{x.name}</b>
              <span className="small mute mono">{x.start}–{x.end}{x.end <= x.start ? " +1" : ""} · {WEEK.filter((i) => x.days[i] === "1").map(wd).join(", ")}</span>
              <span className="tiny mute">{t("att.shift_line", { grace: x.grace_min, brk: x.break_min })}</span>
            </div>
            <button className="btn icon ghost" aria-label={t("att.shift_edit")} onClick={() => setCur(x)}><Icon name="edit" size={18} /></button>
            <button className="btn icon ghost" aria-label={t("delete")} onClick={() => remove(x)}><Icon name="trash" size={18} /></button>
          </div>
        ))}
      </div>
    </Modal>
  );
}
