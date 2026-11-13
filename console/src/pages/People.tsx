import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Camera, type Person, type Sample, type Zone } from "../api";
import { errorText, Field, Icon, initials, Modal, SecureImg, Seg, Select, Switch, useApp } from "../ui";

const CATS = ["guest", "staff", "vip", "visitor", "supplier", "watchlist"];
const blank = (): Partial<Person> => ({ full_name: "", category: "guest", watchlist: false, doc_number: "", nationality: "",
  birth_date: "", sex: "", room: "", notes: "", allowed_zones: [], valid_until: null });

/** The engine keeps times in UTC; the date-time field shows and edits local time. */
function localInput(value: string | null | undefined): string {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function WebcamCapture({ onShot, onClose }: { onShot: (b: Blob) => void; onClose: () => void }) {
  const { t, toast } = useApp();
  const video = useRef<HTMLVideoElement>(null);
  const cb = useRef({ onClose, t, toast });
  cb.current = { onClose, t, toast };
  useEffect(() => {
    // Open the camera once; the parent re-rendering must not restart the stream.
    let stream: MediaStream | null = null;
    let gone = false;
    const fail = () => { cb.current.toast(cb.current.t("enr.cam_denied"), "alert"); cb.current.onClose(); };
    if (!navigator.mediaDevices?.getUserMedia) { fail(); return; }
    navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } } })
      .then((s) => {
        if (gone) { s.getTracks().forEach((x) => x.stop()); return; }
        stream = s;
        if (video.current) video.current.srcObject = s;
      })
      .catch(fail);
    return () => { gone = true; stream?.getTracks().forEach((x) => x.stop()); };
  }, []);
  const shoot = () => {
    const v = video.current;
    if (!v || !v.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext("2d")!.drawImage(v, 0, 0);
    c.toBlob((b) => b && onShot(b), "image/png");
  };
  return (
    <Modal title={t("live.webcam")} onClose={onClose}
      footer={<button className="btn primary" onClick={shoot}><Icon name="webcam" />{t("people.capture")}</button>}>
      <video ref={video} className="cam" autoPlay playsInline muted />
    </Modal>
  );
}

function PersonModal({ id, start, zones, onClose, onChanged }: {
  id: number | null; start: string | null; zones: Zone[]; onClose: () => void; onChanged: () => void;
}) {
  const { t, can, toast } = useApp();
  const edit = can("admin");
  const [p, setP] = useState<Partial<Person>>(blank());
  const [pid, setPid] = useState<number | null>(id);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [cams, setCams] = useState<Camera[]>([]);
  const [webcam, setWebcam] = useState(false);
  const [busy, setBusy] = useState(false);
  const [mrz, setMrz] = useState("");
  const [mrzState, setMrzState] = useState<"" | "ok" | "bad">("");
  const [dup, setDup] = useState<{ text: string; retry: () => void } | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const mrzBox = useRef<HTMLTextAreaElement>(null);
  const pending = useRef<string | null>(start);

  const load = useCallback((which: number) => api<Person>(`/api/persons/${which}`).then((x) => { setP(x); setSamples(x.samples ?? []); }), []);
  useEffect(() => { if (id) load(id).catch(() => onClose()); }, [id, load, onClose]);
  useEffect(() => { if (edit) api<Camera[]>("/api/cameras").then((c) => setCams(c.filter((x) => x.enrollment && x.enabled))).catch(() => undefined); }, [edit]);
  useEffect(() => { if (start === "passport") mrzBox.current?.focus(); }, [start]);

  const save = async (): Promise<number | null> => {
    if (!p.full_name?.trim()) return null;
    setBusy(true);
    try {
      const body = { ...blank(), ...p, valid_until: p.valid_until ? new Date(p.valid_until).toISOString() : null };
      const res = await api<Person>(pid ? `/api/persons/${pid}` : "/api/persons", { method: pid ? "PATCH" : "POST", json: body });
      setPid(res.id); setP(res); onChanged();
      toast(t("set.saved"));
      return res.id;
    } catch (e) { toast(errorText(e, t), "alert"); return null; }
    finally { setBusy(false); }
  };

  const fail = (e: unknown, retry: () => void) => {
    if (e instanceof ApiError && e.code === "duplicate") {
      setDup({ text: t("enr.duplicate", { name: String(e.detail.name ?? "?"), pct: Math.round(Number(e.detail.similarity ?? 0) * 100) }), retry });
    } else toast(errorText(e, t), "alert");
  };
  const done = (which: number) => { toast(t("enr.added")); setDup(null); load(which).catch(() => undefined); onChanged(); };

  const addPhoto = async (blob: Blob, source: string, force = false) => {
    const which = pid ?? (await save());
    if (!which) return toast(t("people.save_first"), "alert");
    const fd = new FormData();
    fd.append("file", blob, "face.png"); fd.append("source", source); fd.append("force", String(force));
    setBusy(true);
    try { await api(`/api/persons/${which}/samples`, { method: "POST", body: fd }); done(which); }
    catch (e) { fail(e, () => addPhoto(blob, source, true)); }
    finally { setBusy(false); }
  };
  const addFromCamera = async (cameraId: number, force = false) => {
    const which = pid ?? (await save());
    if (!which) return toast(t("people.save_first"), "alert");
    setBusy(true);
    try { await api(`/api/persons/${which}/samples/from-camera?camera_id=${cameraId}&force=${force}`, { method: "POST" }); done(which); }
    catch (e) { fail(e, () => addFromCamera(cameraId, true)); }
    finally { setBusy(false); }
  };

  // A passport reader types the two MRZ lines like a keyboard; parse once they are complete.
  useEffect(() => {
    const clean = mrz.replace(/[^A-Za-z0-9<\n\r]/g, "");
    if (clean.replace(/[\n\r]/g, "").length < 72) return;
    const timer = setTimeout(() => {
      api<Record<string, string | boolean>>("/api/mrz/parse", { method: "POST", json: { text: mrz } }).then((r) => {
        if (!r.ok) return;
        setP((x) => ({ ...x, full_name: String(r.full_name || x.full_name || ""), doc_number: String(r.doc_number || ""),
          nationality: String(r.nationality || ""), birth_date: String(r.birth_date || ""), sex: String(r.sex || "") }));
        setMrzState(r.valid ? "ok" : "bad");
        setMrz("");
      }).catch(() => undefined);
    }, 350);
    return () => clearTimeout(timer);
  }, [mrz]);

  // Coming from the Live page with "webcam" or "upload": open that step once the name is saved.
  const afterSave = async () => {
    const which = await save();
    if (which && pending.current === "webcam") setWebcam(true);
    if (which && pending.current === "upload") file.current?.click();
    pending.current = null;
  };
  const remove = async () => {
    if (!pid || !confirm(t("people.delete_confirm"))) return;
    try { await api(`/api/persons/${pid}`, { method: "DELETE" }); onChanged(); onClose(); }
    catch (e) { toast(errorText(e, t), "alert"); }
  };
  const removeSample = async (sid: number) => {
    try { await api(`/api/samples/${sid}`, { method: "DELETE" }); if (pid) await load(pid); onChanged(); }
    catch (e) { toast(errorText(e, t), "alert"); }
  };
  const set = (k: keyof Person) => (e: { target: { value: string } }) => setP({ ...p, [k]: e.target.value });
  const restricted = zones.filter((z) => z.restricted);

  return (
    <Modal wide title={pid ? p.full_name || t("people.edit") : t("people.add")} onClose={onClose}
      footer={edit && <>
        {pid && <button className="btn danger" onClick={remove}><Icon name="trash" size={18} />{t("delete")}</button>}
        <span className="grow" />
        <button className="btn" onClick={onClose}>{t("close")}</button>
        <button className="btn primary" disabled={busy || !p.full_name?.trim()} onClick={afterSave}>{t("save")}</button>
      </>}>
      <fieldset disabled={!edit} style={{ border: 0, padding: 0, margin: 0 }} className="col">
        {edit && (
          <div className="well col" style={{ padding: 14, gap: 8 }}>
            <div className="row"><Icon name="passport" /><b className="small">{t("people.passport_box")}</b>
              {mrzState && <span className={`chip ${mrzState === "ok" ? "" : "warn"}`}>{t(mrzState === "ok" ? "people.mrz_ok" : "people.mrz_bad")}</span>}
            </div>
            <textarea ref={mrzBox} className="input mono" rows={2} spellCheck={false} placeholder={t("people.passport_hint")} value={mrz}
              onChange={(e) => setMrz(e.target.value)} style={{ minHeight: 56, fontSize: 12 }} />
          </div>
        )}
        <div className="form-grid">
          <Field label={t("people.full_name")}><input className="input" value={p.full_name ?? ""} onChange={set("full_name")} /></Field>
          <Field plain label={t("people.category")}>
            <Select label={t("people.category")} value={p.category ?? "guest"} disabled={!edit} onChange={(v) => setP({ ...p, category: v })}
              options={CATS.map((c) => ({ value: c, label: t(`cat.${c}`) }))} />
          </Field>
          <Field label={t("people.doc_number")}><input className="input mono" value={p.doc_number ?? ""} onChange={set("doc_number")} /></Field>
          <Field label={t("people.nationality")}><input className="input" value={p.nationality ?? ""} onChange={set("nationality")} /></Field>
          <Field label={t("people.birth_date")}><input className="input" type="date" value={p.birth_date ?? ""} onChange={set("birth_date")} /></Field>
          <Field plain label={t("people.sex")}>
            <Select label={t("people.sex")} value={p.sex ?? ""} disabled={!edit} onChange={(v) => setP({ ...p, sex: v })}
              options={[{ value: "", label: "–" }, { value: "M", label: "M" }, { value: "F", label: "F" }]} />
          </Field>
          <Field label={t("people.room")}><input className="input" value={p.room ?? ""} onChange={set("room")} /></Field>
          <Field label={t("people.valid_until")}>
            <input className="input" type="datetime-local" value={localInput(p.valid_until)} onChange={(e) => setP({ ...p, valid_until: e.target.value || null })} />
          </Field>
        </div>
        <Switch label={t("people.watchlist")} checked={!!p.watchlist} onChange={(v) => setP({ ...p, watchlist: v })} disabled={!edit} />
        {restricted.length > 0 && (
          <div className="col" style={{ gap: 8 }}>
            <span className="small mute" style={{ fontWeight: 500 }}>{t("people.allowed_zones")}</span>
            <div className="row wrap">
              {restricted.map((z) => {
                const on = p.allowed_zones?.includes(z.id) ?? false;
                return (
                  <button key={z.id} type="button" className={`btn round${on ? " primary" : ""}`} aria-pressed={on}
                    onClick={() => setP({ ...p, allowed_zones: on ? p.allowed_zones!.filter((x) => x !== z.id) : [...(p.allowed_zones ?? []), z.id] })}>
                    {on && <Icon name="check" size={16} />}{z.name}
                  </button>
                );
              })}
            </div>
          </div>
        )}
        <Field label={t("people.notes")}><textarea className="input" value={p.notes ?? ""} onChange={set("notes")} /></Field>
      </fieldset>

      <div className="col">
        <h3 style={{ fontSize: 16 }}>{t("people.samples")}</h3>
        {samples.length === 0 && <p className="small mute">{t("people.no_samples")}</p>}
        <div className="samples">
          {samples.map((s) => (
            <div className="sample" key={s.id} title={`${Math.round(s.quality * 100)}%`}>
              <SecureImg path={`/api/samples/${s.id}/image`} alt="" />
              {edit && <button aria-label={t("delete")} onClick={() => removeSample(s.id)}><Icon name="x" size={14} /></button>}
            </div>
          ))}
        </div>
        {edit && (
          <div className="row wrap">
            <button className="btn" disabled={busy} onClick={() => setWebcam(true)}><Icon name="webcam" />{t("live.webcam")}</button>
            <button className="btn" disabled={busy} onClick={() => file.current?.click()}><Icon name="upload" />{t("live.upload")}</button>
            {cams.map((c) => (
              <button key={c.id} className="btn" disabled={busy} onClick={() => addFromCamera(c.id)}><Icon name="live" />{c.name}</button>
            ))}
            <input ref={file} type="file" accept="image/*" hidden
              onChange={(e) => { const f = e.target.files?.[0]; if (f) addPhoto(f, "upload"); e.target.value = ""; }} />
          </div>
        )}
      </div>

      {webcam && <WebcamCapture onClose={() => setWebcam(false)} onShot={(b) => { setWebcam(false); addPhoto(b, "webcam"); }} />}
      {dup && (
        <Modal title={t("live.enroll_title")} onClose={() => setDup(null)}
          footer={<><button className="btn" onClick={() => setDup(null)}>{t("cancel")}</button><button className="btn primary" onClick={dup.retry}>{t("enr.add_anyway")}</button></>}>
          <p>{dup.text}</p>
        </Modal>
      )}
    </Modal>
  );
}

export default function People({ arg }: { arg: unknown }) {
  const { t, can } = useApp();
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [list, setList] = useState<Person[] | null>(null);
  const [zones, setZones] = useState<Zone[]>([]);
  const a = (arg ?? {}) as { open?: number; create?: string };
  const [open, setOpen] = useState<{ id: number | null; start: string | null } | null>(
    a.open ? { id: a.open, start: null } : a.create ? { id: null, start: a.create } : null);

  const load = useCallback(() => {
    api<{ items: Person[] }>(`/api/persons?q=${encodeURIComponent(q)}&category=${cat}`).then((r) => setList(r.items)).catch(() => setList([]));
  }, [q, cat]);
  useEffect(() => { const timer = setTimeout(load, 200); return () => clearTimeout(timer); }, [load]);
  useEffect(() => { api<Zone[]>("/api/zones").then(setZones).catch(() => undefined); }, []);
  const close = useCallback(() => setOpen(null), []);

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.people")}</h1>
        <div className="row wrap">
          <label className="row input" style={{ width: 300, gap: 8 }}>
            <Icon name="search" size={18} />
            <input aria-label={t("people.search")} placeholder={t("people.search")} value={q} onChange={(e) => setQ(e.target.value)}
              style={{ border: 0, background: "transparent", outline: "none", width: "100%" }} />
          </label>
          {can("admin") && <button className="btn primary" onClick={() => setOpen({ id: null, start: null })}><Icon name="plus" />{t("people.add")}</button>}
        </div>
      </div>
      <Seg value={cat} onChange={setCat} label={t("people.category")}
        options={[{ value: "", label: t("people.all") }, ...CATS.map((c) => ({ value: c, label: t(`cat.${c}`) }))]} />
      {list && list.length === 0 && <div className="glass panel empty">{t("people.empty")}</div>}
      <div className="grid stagger">
        {list?.map((p) => (
          <button key={p.id} className="card glass" onClick={() => setOpen({ id: p.id, start: null })}>
            <SecureImg className="avatar" alt="" path={p.face_sample_id ? `/api/samples/${p.face_sample_id}/image` : null} fallback={initials(p.full_name)} />
            <span className="col grow" style={{ gap: 5 }}>
              <b className="ellipsis">{p.full_name}</b>
              <span className="row wrap" style={{ gap: 6 }}>
                <span className={`chip ${p.category === "watchlist" || p.watchlist ? "red" : ""}`}>{t(`cat.${p.watchlist ? "watchlist" : p.category}`)}</span>
                {p.room && <span className="chip plain">{p.room}</span>}
                {!p.sample_count && <span className="chip warn"><Icon name="alert" size={13} />0</span>}
              </span>
            </span>
          </button>
        ))}
      </div>
      {open && <PersonModal id={open.id} start={open.start} zones={zones} onClose={close} onChanged={load} />}
    </>
  );
}
