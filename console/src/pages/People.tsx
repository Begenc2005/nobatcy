import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Camera, type PassportRead, type Person, type Sample, type Shift, type Zone } from "../api";
import { CATEGORIES, catLabel, siteOf, WORKFORCE } from "../site";
import { errorText, Field, Icon, initials, Modal, SecureImg, Seg, Select, Switch, useApp } from "../ui";

const blank = (mode?: string): Partial<Person> => ({ full_name: "", category: CATEGORIES[siteOf(mode)][0], watchlist: false,
  doc_number: "", nationality: "", birth_date: "", sex: "", room: "", notes: "", allowed_zones: [], valid_until: null, shift_id: null });

/** The engine keeps times in UTC; the date-time field shows and edits local time. */
function localInput(value: string | null | undefined): string {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function WebcamCapture({ onShot, onClose, doc }: { onShot: (b: Blob) => void; onClose: () => void; doc?: boolean }) {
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
    // A document needs every pixel the camera has (and the rear camera on a tablet).
    navigator.mediaDevices.getUserMedia({ video: doc ? { width: { ideal: 1920 }, height: { ideal: 1080 }, facingMode: { ideal: "environment" } }
      : { width: { ideal: 1280 }, height: { ideal: 720 } } })
      .then((s) => {
        if (gone) { s.getTracks().forEach((x) => x.stop()); return; }
        stream = s;
        if (video.current) video.current.srcObject = s;
      })
      .catch(fail);
    return () => { gone = true; stream?.getTracks().forEach((x) => x.stop()); };
  }, [doc]);
  const shoot = () => {
    const v = video.current;
    if (!v || !v.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext("2d")!.drawImage(v, 0, 0);
    c.toBlob((b) => b && onShot(b), "image/png");
  };
  return (
    <Modal title={t(doc ? "people.passport_photo" : "live.webcam")} onClose={onClose}
      footer={<button className="btn primary" onClick={shoot}><Icon name="webcam" />{t("people.capture")}</button>}>
      <video ref={video} className="cam" autoPlay playsInline muted />
    </Modal>
  );
}

const POSES = ["front", "left", "right", "up", "down"] as const;

/** Webcam enrolment in a few poses: the same face slightly turned is recognised far more reliably later. */
function GuidedCapture({ onShot, onClose }: { onShot: (b: Blob) => Promise<boolean>; onClose: (added: number) => void }) {
  const { t, toast } = useApp();
  const video = useRef<HTMLVideoElement>(null);
  const [step, setStep] = useState(0);
  const [added, setAdded] = useState(0);
  const [busy, setBusy] = useState(false);
  const cb = useRef({ onClose, t, toast });
  cb.current = { onClose, t, toast };
  useEffect(() => {
    let stream: MediaStream | null = null;
    let gone = false;
    const fail = () => { cb.current.toast(cb.current.t("enr.cam_denied"), "alert"); cb.current.onClose(0); };
    if (!navigator.mediaDevices?.getUserMedia) { fail(); return; }
    navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } } })
      .then((x) => {
        if (gone) { x.getTracks().forEach((y) => y.stop()); return; }
        stream = x;
        if (video.current) video.current.srcObject = x;
      })
      .catch(fail);
    return () => { gone = true; stream?.getTracks().forEach((x) => x.stop()); };
  }, []);
  const next = (got: number) => { if (step + 1 >= POSES.length) onClose(got); else setStep(step + 1); };
  const shoot = () => {
    const v = video.current;
    if (!v || !v.videoWidth || busy) return;
    const c = document.createElement("canvas");
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext("2d")!.drawImage(v, 0, 0);
    setBusy(true);
    c.toBlob(async (b) => {
      if (!b) return setBusy(false);
      const ok = await onShot(b);
      setBusy(false);
      if (ok) { setAdded(added + 1); next(added + 1); }  // a refused photo keeps the same pose: take it again
    }, "image/png");
  };
  const pose = POSES[step];
  return (
    <Modal title={t("guide.title")} onClose={() => onClose(added)} footer={<>
      <span className="small mute grow">{t("guide.added", { n: added })}</span>
      {step > 0 && <button className="btn" disabled={busy} onClick={() => next(added)}>{t("guide.skip")}</button>}
      {added > 0 && <button className="btn" disabled={busy} onClick={() => onClose(added)}>{t("guide.finish")}</button>}
      <button className="btn primary" disabled={busy} onClick={shoot}>{busy ? <span className="spinner" /> : <Icon name="webcam" />}{t("people.capture")}</button>
    </>}>
      <div className="guide-steps" aria-hidden="true">
        {POSES.map((p, i) => <span key={p} className={i < step ? "done" : i === step ? "now" : ""} />)}
      </div>
      <div className="guide-cam">
        <video ref={video} className="cam mirror" autoPlay playsInline muted />
        <span className={`guide-oval ${pose}`} />
      </div>
      <div className="row" style={{ gap: 12 }}>
        <span className={`guide-arrow ${pose}`}><Icon name={pose === "front" ? "scan" : "arrow"} size={22} /></span>
        <div className="col" style={{ gap: 2 }}>
          <b>{t(`guide.${pose}`)} <span className="mono tiny mute">{step + 1}/{POSES.length}</span></b>
          <span className="small mute">{t("guide.hint")}</span>
        </div>
      </div>
    </Modal>
  );
}

function PersonModal({ id, start, read, zones, onClose, onChanged }: {
  id: number | null; start: string | null; read?: PassportRead | null; zones: Zone[]; onClose: () => void; onChanged: () => void;
}) {
  const { t, can, toast, settings } = useApp();
  const edit = can("admin");
  const mode = siteOf(settings?.site_mode);
  const [p, setP] = useState<Partial<Person>>(() => blank(settings?.site_mode));
  const [shifts, setShifts] = useState<Shift[]>([]);
  useEffect(() => { api<Shift[]>("/api/shifts").then(setShifts).catch(() => undefined); }, []);
  const [pid, setPid] = useState<number | null>(id);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [cams, setCams] = useState<Camera[]>([]);
  const [webcam, setWebcam] = useState<"" | "face" | "doc">("");
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState<{ id: number; face: boolean } | null>(null);
  const [expired, setExpired] = useState(false);
  const docFile = useRef<HTMLInputElement>(null);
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
      const body = { ...blank(settings?.site_mode), ...p, valid_until: p.valid_until ? new Date(p.valid_until).toISOString() : null };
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

  const addPhoto = async (blob: Blob, source: string, force = false, quiet = false): Promise<boolean> => {
    const which = pid ?? (await save());
    if (!which) { toast(t("people.save_first"), "alert"); return false; }
    const fd = new FormData();
    fd.append("file", blob, "face.png"); fd.append("source", source); fd.append("force", String(force));
    setBusy(true);
    try {
      await api(`/api/persons/${which}/samples`, { method: "POST", body: fd });
      if (quiet) { setDup(null); load(which).catch(() => undefined); onChanged(); } else done(which);
      return true;
    } catch (e) { fail(e, () => { addPhoto(blob, source, true); }); return false; }
    finally { setBusy(false); }
  };
  /** Several photos chosen at once are added one after the other. */
  const addFiles = async (files: File[]) => {
    let n = 0;
    for (const f of files) if (await addPhoto(f, "upload", false, files.length > 1)) n += 1;
    if (files.length > 1) toast(t("guide.added", { n }));
  };
  const addFromCamera = async (cameraId: number, force = false) => {
    const which = pid ?? (await save());
    if (!which) return toast(t("people.save_first"), "alert");
    setBusy(true);
    try { await api(`/api/persons/${which}/samples/from-camera?camera_id=${cameraId}&force=${force}`, { method: "POST" }); done(which); }
    catch (e) { fail(e, () => addFromCamera(cameraId, true)); }
    finally { setBusy(false); }
  };

  /** Fill the form from a passport, however it was read (reader, watched folder, picture). */
  const applyRead = useCallback((r: PassportRead) => {
    setP((x) => ({ ...x, full_name: String(r.full_name || x.full_name || ""), doc_number: String(r.doc_number || ""),
      nationality: String(r.nationality || ""), birth_date: String(r.birth_date || ""), sex: String(r.sex || "") }));
    // A picture too small to tell similar letters apart is treated like a read with errors: check every field.
    setMrzState(r.valid && r.sharp !== false ? "ok" : "bad");
    setExpired(!!r.expired);
    setScan(r.id && r.has_image ? { id: r.id, face: !!r.face } : null);
  }, []);
  useEffect(() => { if (read?.ok) applyRead(read); }, [read, applyRead]);
  // A passport reader types the two MRZ lines like a keyboard; parse once they are complete.
  useEffect(() => {
    const clean = mrz.replace(/[^A-Za-z0-9<\n\r]/g, "");
    if (clean.replace(/[\n\r]/g, "").length < 72) return;
    const timer = setTimeout(() => {
      api<PassportRead>("/api/mrz/parse", { method: "POST", json: { text: mrz } }).then((r) => {
        if (!r.ok) return;
        applyRead(r);
        setMrz("");
      }).catch(() => undefined);
    }, 350);
    return () => clearTimeout(timer);
  }, [mrz, applyRead]);
  /** Read the MRZ from a picture of the passport (PC camera, scanner, phone photo). */
  const scanPassport = async (blob: Blob) => {
    const fd = new FormData();
    fd.append("file", blob, "passport.png");
    setBusy(true);
    try {
      const r = await api<PassportRead>("/api/passport/read", { method: "POST", body: fd });
      if (r.ok) applyRead(r); else toast(t(`enr.${r.error === "ocr_unavailable" ? "ocr_unavailable" : "not_mrz"}`), "alert");
    } catch (e) { toast(errorText(e, t), "alert"); }
    finally { setBusy(false); }
  };
  const addPassportFace = async (force = false) => {
    if (!scan) return;
    const which = pid ?? (await save());
    if (!which) return toast(t("people.save_first"), "alert");
    setBusy(true);
    try { await api(`/api/persons/${which}/samples/from-passport?read_id=${scan.id}&force=${force}`, { method: "POST" }); done(which); }
    catch (e) { fail(e, () => addPassportFace(true)); }
    finally { setBusy(false); }
  };

  // Coming from the Live page with "webcam" or "upload": open that step once the name is saved.
  const afterSave = async () => {
    const which = await save();
    if (which && pending.current === "webcam") setWebcam("face");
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
  // Zones with an entry rule; a person can be let into single ones here (a bank vault admits nobody else).
  const ruled: Record<string, string[]> = { hotel: ["guests", "vip", "staff"], bank: ["vip", "staff", "vault"], market: [] };
  const restricted = zones.filter((z) => z.restricted || ruled[mode].includes(z.kind));
  const cats = CATEGORIES[mode].includes(p.category ?? "") || !p.category ? CATEGORIES[mode] : [...CATEGORIES[mode], p.category];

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
              {busy && !mrzState && <span className="chip plain">{t("people.reading")}</span>}
              {mrzState && <span className={`chip ${mrzState === "ok" ? "" : "warn"}`}>{t(mrzState === "ok" ? "people.mrz_ok" : "people.mrz_bad")}</span>}
              {expired && <span className="chip red">{t("people.mrz_expired")}</span>}
            </div>
            <textarea ref={mrzBox} className="input mono" rows={2} spellCheck={false} placeholder={t("people.passport_hint")} value={mrz}
              onChange={(e) => setMrz(e.target.value)} style={{ minHeight: 56, fontSize: 12 }} />
            <div className="row wrap">
              <button type="button" className="btn" disabled={busy} onClick={() => setWebcam("doc")}><Icon name="webcam" size={18} />{t("people.passport_photo")}</button>
              <button type="button" className="btn" disabled={busy} onClick={() => docFile.current?.click()}><Icon name="upload" size={18} />{t("people.passport_upload")}</button>
              {scan?.face && <button type="button" className="btn primary" disabled={busy} onClick={() => addPassportFace()}><Icon name="people" size={18} />{t("people.passport_face")}</button>}
              <input ref={docFile} type="file" accept="image/*" hidden
                onChange={(e) => { const f = e.target.files?.[0]; if (f) scanPassport(f); e.target.value = ""; }} />
            </div>
          </div>
        )}
        <div className="form-grid">
          <Field label={t("people.full_name")}><input className="input" value={p.full_name ?? ""} onChange={set("full_name")} /></Field>
          <Field plain label={t("people.category")}>
            <Select label={t("people.category")} value={p.category ?? cats[0]} disabled={!edit} onChange={(v) => setP({ ...p, category: v })}
              options={cats.map((c) => ({ value: c, label: catLabel(t, mode, c) }))} />
          </Field>
          {WORKFORCE.includes(p.category ?? "") && (
            <Field plain label={t("att.shift")} hint={shifts.length ? t("att.shift_hint") : t("att.no_shifts")}>
              <Select label={t("att.shift")} value={String(p.shift_id ?? "")} disabled={!edit}
                onChange={(v) => setP({ ...p, shift_id: v ? Number(v) : null })}
                options={[{ value: "", label: t("att.no_shift") }, ...shifts.map((x) => ({ value: String(x.id), label: `${x.name} · ${x.start}–${x.end}` }))]} />
            </Field>
          )}
          <Field label={t("people.doc_number")}><input className="input mono" value={p.doc_number ?? ""} onChange={set("doc_number")} /></Field>
          <Field label={t("people.nationality")}><input className="input" value={p.nationality ?? ""} onChange={set("nationality")} /></Field>
          <Field label={t("people.birth_date")}><input className="input" type="date" value={p.birth_date ?? ""} onChange={set("birth_date")} /></Field>
          <Field plain label={t("people.sex")}>
            <Select label={t("people.sex")} value={p.sex ?? ""} disabled={!edit} onChange={(v) => setP({ ...p, sex: v })}
              options={[{ value: "", label: "–" }, { value: "M", label: "M" }, { value: "F", label: "F" }]} />
          </Field>
          {mode === "hotel" && <Field label={t("people.room")}><input className="input" value={p.room ?? ""} onChange={set("room")} /></Field>}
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
            <button className="btn" disabled={busy} onClick={() => setWebcam("face")}><Icon name="webcam" />{t("live.webcam")}</button>
            <button className="btn" disabled={busy} onClick={() => file.current?.click()}><Icon name="upload" />{t("live.upload")}</button>
            {cams.map((c) => (
              <button key={c.id} className="btn" disabled={busy} onClick={() => addFromCamera(c.id)}><Icon name="live" />{c.name}</button>
            ))}
            <input ref={file} type="file" accept="image/*" multiple hidden
              onChange={(e) => { const f = Array.from(e.target.files ?? []); if (f.length) addFiles(f); e.target.value = ""; }} />
          </div>
        )}
        {edit && samples.length < 3 && (
          <div className="row tip" style={{ gap: 10 }}>
            <Icon name="alert" size={18} />
            <span className="small">{t("people.more_photos", { n: samples.length })}</span>
          </div>
        )}
      </div>

      {webcam === "face" && <GuidedCapture onShot={(b) => addPhoto(b, "webcam", false, true)}
        onClose={(n) => { setWebcam(""); if (n) toast(t("guide.added", { n })); }} />}
      {webcam === "doc" && <WebcamCapture doc onClose={() => setWebcam("")} onShot={(b) => { setWebcam(""); scanPassport(b); }} />}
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
  const { t, can, settings } = useApp();
  const mode = siteOf(settings?.site_mode);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [list, setList] = useState<Person[] | null>(null);
  const [total, setTotal] = useState(0);
  const [zones, setZones] = useState<Zone[]>([]);
  type Open = { id: number | null; start: string | null; read?: PassportRead | null };
  const fromArg = (x: unknown): Open | null => {
    const a = (x ?? {}) as { open?: number; create?: string; read?: PassportRead };
    return a.open ? { id: a.open, start: null } : a.create ? { id: null, start: a.create, read: a.read } : null;
  };
  const [open, setOpen] = useState<Open | null>(() => fromArg(arg));
  // A passport can arrive while this page is already showing: open the form for it then, too.
  const seen = useRef(arg);
  useEffect(() => { if (arg !== seen.current) { seen.current = arg; const o = fromArg(arg); if (o) setOpen(o); } }, [arg]);
  const PAGE = 200;
  const load = useCallback(() => {
    api<{ total: number; items: Person[] }>(`/api/persons?q=${encodeURIComponent(q)}&category=${cat}&limit=${PAGE}`)
      .then((r) => { setList(r.items); setTotal(r.total); }).catch(() => setList([]));
  }, [q, cat]);
  const more = () => {
    api<{ total: number; items: Person[] }>(`/api/persons?q=${encodeURIComponent(q)}&category=${cat}&limit=${PAGE}&offset=${list?.length ?? 0}`)
      .then((r) => { setList((x) => [...(x ?? []), ...r.items]); setTotal(r.total); }).catch(() => undefined);
  };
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
        options={[{ value: "", label: t("people.all") }, ...CATEGORIES[mode].map((c) => ({ value: c, label: catLabel(t, mode, c) }))]} />
      {list && list.length === 0 && <div className="glass panel empty">{t("people.empty")}</div>}
      <div className="grid stagger">
        {list?.map((p) => (
          <button key={p.id} className="card glass" onClick={() => setOpen({ id: p.id, start: null })}>
            <SecureImg className="avatar" alt="" path={p.face_sample_id ? `/api/samples/${p.face_sample_id}/image` : null} fallback={initials(p.full_name)} />
            <span className="col grow" style={{ gap: 5 }}>
              <b className="ellipsis">{p.full_name}</b>
              <span className="row wrap" style={{ gap: 6 }}>
                <span className={`chip ${p.category === "watchlist" || p.watchlist ? "red" : ""}`}>{catLabel(t, mode, p.watchlist ? "watchlist" : p.category)}</span>
                {p.room && <span className="chip plain">{p.room}</span>}
                {!p.sample_count && <span className="chip warn"><Icon name="alert" size={13} />0</span>}
              </span>
            </span>
          </button>
        ))}
      </div>
      {list && total > list.length && (
        <div className="row" style={{ justifyContent: "center" }}>
          <button className="btn" onClick={more}>{t("people.more", { n: total - list.length })}</button>
        </div>
      )}
      {open && <PersonModal key={open.read?.id ?? open.id ?? "new"} id={open.id} start={open.start} read={open.read} zones={zones} onClose={close} onChanged={load} />}
    </>
  );
}
