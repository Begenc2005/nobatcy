import { useCallback, useEffect, useState } from "react";
import { api, type Camera, type Zone } from "../api";
import { KINDS as KINDS_OF, kindLabel as siteKindLabel, siteOf } from "../site";
import { errorText, Field, Icon, Modal, Select, Switch, useApp } from "../ui";

const DOT: Record<string, string> = { online: "on", offline: "off", connecting: "wait", disabled: "" };

export default function Cameras() {
  const { t, can, toast, settings } = useApp();
  // Each site has its own kinds of zone (the site type is fixed at setup). A market marks a zone
  // "staff only" with a switch beside its kind; a hotel and a bank say who may be there with the kind itself.
  const mode = siteOf(settings?.site_mode);
  const market = mode === "market";
  const KINDS = KINDS_OF[mode];
  const kindOf = (z: Partial<Zone>) => {
    const k = KINDS.includes(z.kind ?? "") ? (z.kind as string) : "normal";
    return !market && k === "normal" && z.restricted ? "staff" : k;
  };
  const kindLabel = (k: string) => (!market && k === "normal" ? t("zonekind.public") : siteKindLabel(t, mode, k));
  const edit = can("admin");
  const [cams, setCams] = useState<Camera[] | null>(null);
  const [zones, setZones] = useState<Zone[]>([]);
  const [cam, setCam] = useState<Partial<Camera> | null>(null);
  const [zone, setZone] = useState<Partial<Zone> | null>(null);
  const [test, setTest] = useState("");

  const load = useCallback(() => {
    api<Camera[]>("/api/cameras").then(setCams).catch(() => setCams([]));
    api<Zone[]>("/api/zones").then(setZones).catch(() => undefined);
  }, []);
  useEffect(() => { load(); const timer = setInterval(load, 5000); return () => clearInterval(timer); }, [load]);

  const run = async (fn: () => Promise<unknown>, after: () => void) => {
    try { await fn(); after(); load(); toast(t("set.saved")); } catch (e) { toast(errorText(e, t), "alert"); }
  };
  const saveCam = () => cam && run(() => api(cam.id ? `/api/cameras/${cam.id}` : "/api/cameras", {
    method: cam.id ? "PATCH" : "POST",
    json: { name: cam.name, url: cam.url, enabled: cam.enabled ?? true, enrollment: cam.enrollment ?? false, zone_id: cam.zone_id || null },
  }), () => setCam(null));
  const saveZone = () => zone && run(() => api(zone.id ? `/api/zones/${zone.id}` : "/api/zones", {
    method: zone.id ? "PATCH" : "POST",
    json: { name: zone.name, restricted: market ? zone.restricted ?? false : kindOf(zone) === "staff",
      dwell_limit_s: Math.max(0, Number(zone.dwell_limit_s) || 0), kind: kindOf(zone) },
  }), () => setZone(null));
  const testCam = async () => {
    setTest(t("loading"));
    try {
      const r = await api<{ ok: boolean; width: number; height: number }>("/api/cameras/test", { method: "POST", json: { url: cam?.url } });
      setTest(r.ok ? t("cam.test_ok", { w: r.width, h: r.height }) : t("cam.test_fail"));
    } catch { setTest(t("cam.test_fail")); }
  };
  const zoneName = (id: number | null) => zones.find((z) => z.id === id)?.name ?? t("cam.no_zone");

  return (
    <>
      <div className="page-head">
        <h1>{t("nav.cameras")}</h1>
        {edit && <button className="btn primary" onClick={() => { setTest(""); setCam({ enabled: true }); }}><Icon name="plus" />{t("cam.add")}</button>}
      </div>
      {cams && cams.length === 0 && <div className="glass panel empty">{t("cam.empty")}</div>}
      <div className="grid stagger">
        {cams?.map((c) => (
          <button key={c.id} className="card glass" disabled={!edit} onClick={() => { setTest(""); setCam(c); }} style={{ cursor: edit ? "pointer" : "default" }}>
            <span className="avatar"><Icon name="live" size={24} /></span>
            <span className="col grow" style={{ gap: 5 }}>
              <b className="ellipsis">{c.name}</b>
              <span className="row wrap small mute" style={{ gap: 6 }}>
                <span className={`dot ${DOT[c.status] ?? ""}`} />{t(`st.${c.status}`)}
                {c.status === "online" && <span className="mono">{c.fps} fps</span>}
              </span>
              <span className="row wrap" style={{ gap: 6 }}>
                <span className="chip plain">{zoneName(c.zone_id)}</span>
                {c.enrollment && <span className="chip">{t("live.enroll_title")}</span>}
              </span>
            </span>
          </button>
        ))}
      </div>

      <div className="page-head" style={{ marginTop: 8 }}>
        <h2 style={{ fontSize: 20 }}>{t("zone.title")}</h2>
        {edit && <button className="btn" onClick={() => setZone({ dwell_limit_s: 0 })}><Icon name="plus" />{t("zone.add")}</button>}
      </div>
      {zones.length === 0 && <div className="glass panel empty">{t("zone.empty")}</div>}
      <div className="grid stagger">
        {zones.map((z) => (
          <button key={z.id} className="card glass" disabled={!edit} onClick={() => setZone(z)} style={{ cursor: edit ? "pointer" : "default" }}>
            <span className="col grow" style={{ gap: 6 }}>
              <b className="ellipsis">{z.name}</b>
              <span className="row wrap" style={{ gap: 6 }}>
                {(!market || kindOf(z) !== "normal") && <span className={`chip${kindOf(z) === "normal" ? " plain" : ""}`}>{kindLabel(kindOf(z))}</span>}
                {market && z.restricted && <span className="chip red">{t("rule.unauthorized_zone")}</span>}
                {z.dwell_limit_s > 0 && <span className="chip warn mono">{z.dwell_limit_s}s</span>}
              </span>
            </span>
          </button>
        ))}
      </div>

      {cam && (
        <Modal title={cam.id ? t("cam.edit") : t("cam.add")} onClose={() => setCam(null)} footer={<>
          {cam.id && <button className="btn danger" onClick={() => confirm(t("cam.delete_confirm")) && run(() => api(`/api/cameras/${cam.id}`, { method: "DELETE" }), () => setCam(null))}><Icon name="trash" size={18} />{t("delete")}</button>}
          <span className="grow" />
          <button className="btn" onClick={() => setCam(null)}>{t("cancel")}</button>
          <button className="btn primary" disabled={!cam.name?.trim() || !cam.url?.trim()} onClick={saveCam}>{t("save")}</button>
        </>}>
          <Field label={t("name")}><input className="input" value={cam.name ?? ""} onChange={(e) => setCam({ ...cam, name: e.target.value })} /></Field>
          <Field label={t("cam.url")} hint={t("cam.url_hint")}>
            <input className="input mono" value={cam.url ?? ""} onChange={(e) => setCam({ ...cam, url: e.target.value })} />
          </Field>
          <div className="row wrap">
            <button className="btn" disabled={!cam.url?.trim()} onClick={testCam}>{t("cam.test")}</button>
            <span className="small mute">{test}</span>
          </div>
          <Field plain label={t("cam.zone")}>
            <Select label={t("cam.zone")} value={cam.zone_id ?? 0} onChange={(v) => setCam({ ...cam, zone_id: v || null })}
              options={[{ value: 0, label: t("cam.no_zone") }, ...zones.map((z) => ({ value: z.id, label: z.name }))]} />
          </Field>
          <Switch label={t("cam.enrollment")} checked={!!cam.enrollment} onChange={(v) => setCam({ ...cam, enrollment: v })} />
          <Switch label={t("cam.enabled")} checked={cam.enabled ?? true} onChange={(v) => setCam({ ...cam, enabled: v })} />
        </Modal>
      )}

      {zone && (
        <Modal title={zone.id ? t("cam.zone") : t("zone.add")} onClose={() => setZone(null)} footer={<>
          {zone.id && <button className="btn danger" onClick={() => confirm(t("zone.delete_confirm")) && run(() => api(`/api/zones/${zone.id}`, { method: "DELETE" }), () => setZone(null))}><Icon name="trash" size={18} />{t("delete")}</button>}
          <span className="grow" />
          <button className="btn" onClick={() => setZone(null)}>{t("cancel")}</button>
          <button className="btn primary" disabled={!zone.name?.trim()} onClick={saveZone}>{t("save")}</button>
        </>}>
          <Field label={t("name")}><input className="input" value={zone.name ?? ""} onChange={(e) => setZone({ ...zone, name: e.target.value })} /></Field>
          {market && <Switch label={t("zone.restricted")} checked={!!zone.restricted} onChange={(v) => setZone({ ...zone, restricted: v })} />}
          <Field plain label={t(market ? "zone.kind" : "zone.who")} hint={t(market ? "zone.kind_hint" : `zone.kind_hint_${mode}`)}>
            <Select label={t(market ? "zone.kind" : "zone.who")} value={kindOf(zone)}
              onChange={(v) => setZone({ ...zone, kind: v, restricted: market ? zone.restricted : v === "staff" })}
              options={KINDS.map((k) => ({ value: k, label: kindLabel(k) }))} />
          </Field>
          <Field label={t("zone.dwell")} hint={t("zone.dwell_hint")}>
            <input className="input mono" type="number" min={0} value={zone.dwell_limit_s ?? 0} onChange={(e) => setZone({ ...zone, dwell_limit_s: Math.max(0, Number(e.target.value) || 0) })} />
          </Field>
        </Modal>
      )}
    </>
  );
}
