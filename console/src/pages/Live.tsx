import { useEffect, useMemo, useRef, useState } from "react";
import { catLabel } from "../site";
import { api, imageUrl, socket, type Camera, type Ev, type Person, type Stats, type Track, type Zone } from "../api";
import { CountUp, Icon, initials, SecureImg, timeOf, useApp } from "../ui";

interface Meta { status: string; fps: number; tracks: Track[]; w: number; h: number }

/** One camera: the video frame with the people boxes drawn over it. */
function Stage({ camera }: { camera: Camera }) {
  const { t } = useApp();
  const img = useRef<HTMLImageElement>(null);
  const lastUrl = useRef<string | null>(null);
  const [meta, setMeta] = useState<Meta>({ status: "connecting", fps: 0, tracks: [], w: 16, h: 9 });
  const [hasFrame, setHasFrame] = useState(false);

  useEffect(() => {
    setHasFrame(false);
    setMeta({ status: "connecting", fps: 0, tracks: [], w: 16, h: 9 });
    const stop = socket(`/api/ws/live/${camera.id}`, (m) => {
      const buf = m.data as ArrayBuffer;
      const n = new DataView(buf).getUint32(0);
      const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
      setMeta({ status: head.status, fps: head.fps ?? 0, tracks: head.tracks ?? [], w: head.w || 16, h: head.h || 9 });
      if (buf.byteLength > 4 + n && img.current) {
        const url = URL.createObjectURL(new Blob([new Uint8Array(buf, 4 + n)], { type: "image/jpeg" }));
        img.current.src = url;
        if (lastUrl.current) URL.revokeObjectURL(lastUrl.current);
        lastUrl.current = url;
        setHasFrame(true);
      }
    });
    return () => { stop(); if (lastUrl.current) URL.revokeObjectURL(lastUrl.current); lastUrl.current = null; };
  }, [camera.id]);

  const live = meta.status === "online";
  return (
    <section className="stage pop" aria-label={camera.name}>
      <div className="frame" style={{ aspectRatio: `${meta.w} / ${meta.h}`, width: `min(100%, calc(min(72vh, 760px) * ${(meta.w / meta.h).toFixed(4)}))` }}>
        <img ref={img} className="video" alt="" style={{ visibility: hasFrame ? "visible" : "hidden" }} />
        {hasFrame && meta.tracks.map((k) => {
          const alert = k.alerts.length > 0;
          const cls = alert ? "alert" : k.state;
          return (
            <div key={k.id} className={`box ${cls}`} style={{
              left: `${k.box[0] * 100}%`, top: `${k.box[1] * 100}%`,
              width: `${(k.box[2] - k.box[0]) * 100}%`, height: `${(k.box[3] - k.box[1]) * 100}%`,
            }}>
              {(k.state !== "analyzing" || alert) && (
                <span className={`label${k.box[1] < 0.09 ? " inside" : ""}`}>
                  <span>{k.state === "recognized" ? <>{k.name} <b>{Math.round(k.score * 100)}%</b></> : t(k.state === "unknown" ? "live.unknown_person" : "live.analyzing")}</span>
                  {alert && <small>{t(`rule.${k.alerts[0]}`)}</small>}
                </span>
              )}
            </div>
          );
        })}
      </div>
      <div className="tag row" style={{ left: 16, top: 16 }}>
        <span className={`dot ${live ? "on" : meta.status === "connecting" ? "wait" : "off"}`} />{camera.name}
      </div>
      <div className="tag mono" style={{ right: 16, top: 16, fontSize: 12, fontWeight: 500 }}>
        {live ? `${meta.fps.toFixed(1)} fps · ${meta.tracks.length}` : t(meta.status === "connecting" ? "live.connecting" : "live.offline")}
      </div>
    </section>
  );
}

/** A camera in the list under the live view: a picture refreshed every few seconds; a click shows it above. */
function CamTile({ camera, active, zone, onPick }: { camera: Camera; active: boolean; zone: string; onPick: () => void }) {
  const { t } = useApp();
  const [url, setUrl] = useState("");
  const online = camera.status === "online";
  useEffect(() => {
    let made = "";
    let alive = true;
    const load = () => imageUrl(`/api/cameras/${camera.id}/snapshot.jpg`).then((u) => {
      if (!alive) return URL.revokeObjectURL(u);
      if (made) URL.revokeObjectURL(made);
      made = u; setUrl(u);
    }).catch(() => undefined);
    load();
    const timer = setInterval(load, 5000);
    return () => { alive = false; clearInterval(timer); if (made) URL.revokeObjectURL(made); };
  }, [camera.id]);
  return (
    <button className="cam-tile" aria-pressed={active} onClick={onPick} title={camera.name}>
      <span className="cam-pic" style={url ? { backgroundImage: `url(${url})` } : undefined}>
        {!url && <Icon name="live" size={22} />}
        {active && <span className="cam-showing">{t("live.showing")}</span>}
      </span>
      <span className="col" style={{ gap: 3, minWidth: 0, textAlign: "left" }}>
        <b className="row ellipsis" style={{ gap: 7, fontSize: 14 }}><span className={`dot ${online ? "on" : "off"}`} />{camera.name}</b>
        <span className="tiny mute ellipsis">{zone || t("live.no_zone")}</span>
        <span className="tiny mono mute">{online ? `${camera.fps.toFixed(1)} fps · ${t("live.people_n", { n: camera.in_view })}` : t("live.offline")}</span>
      </span>
    </button>
  );
}

export default function Live({ stats, events }: { stats: Stats | null; events: Ev[] }) {
  const { t, lang, go, settings } = useApp();
  const [cameras, setCameras] = useState<Camera[] | null>(null);
  const [zones, setZones] = useState<Zone[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [person, setPerson] = useState<Person | null>(null);

  useEffect(() => {
    const load = () => api<Camera[]>("/api/cameras").then((c) => {
      const on = c.filter((x) => x.enabled);
      setCameras(on);
      setSelected((s) => (s && on.some((x) => x.id === s) ? s : on[0]?.id ?? null));
    }).catch(() => setCameras([]));
    load();
    api<Zone[]>("/api/zones").then(setZones).catch(() => undefined);
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, []);

  // The newest of: a recognised person, or an alert about someone the system does not know.
  const top = useMemo(() => events.find((e) => (e.kind === "recognized" && e.person_id) || (e.kind === "alert" && !e.person_id)), [events]);
  const intruder = top && top.kind === "alert" ? top : null;
  const last = top && !intruder ? top : undefined;
  useEffect(() => {
    if (!last?.person_id) return setPerson(null);
    api<Person>(`/api/persons/${last.person_id}`).then(setPerson).catch(() => setPerson(null));
  }, [last?.person_id]);

  const cam = cameras?.find((c) => c.id === selected) ?? null;
  const pct = last ? Math.round(last.score * 100) : 0;

  return (
    <>
      <div className="kpis stagger" role="group" aria-label={t("live.today")}>
        <Kpi tone="teal" icon="eye" label={t("live.in_view")} value={stats?.in_view} />
        <Kpi tone="green" icon="usercheck" label={t("live.recognized")} value={stats?.recognized_today} />
        <Kpi tone="amber" icon="userx" label={t("live.unknown")} value={stats?.unknown_today} />
        <Kpi tone="red" icon="siren" label={t("live.alerts")} value={stats?.alerts_today} onClick={() => go("events")} />
        <Kpi tone="slate" icon="cameras" label={t("live.cameras_online")} value={stats?.cameras_online} total={stats?.cameras_total} />
      </div>
      <div className="bento">
        {cam ? <Stage key={cam.id} camera={cam} /> : (
          <section className="stage pop"><p className="empty" style={{ color: "#c8d2da" }}>{cameras === null ? t("loading") : t("live.no_cameras")}</p></section>
        )}

        <section className={`glass panel pop col spot${intruder ? " spot-alert" : last ? " spot-ok" : ""}`} style={{ flex: "1 1 340px", minWidth: 0, gap: 18 }} aria-label={t("live.last")}>
          <div className="row between">
            <h2 className="small mute" style={{ fontWeight: 600 }}>{t(intruder ? "live.last_alert" : "live.last")}</h2>
            {last && <span className="chip">{t("live.match")}</span>}
            {intruder && <span className="chip red">{t("live.alert_chip")}</span>}
          </div>
          {intruder ? (
            <>
              <div className="row" style={{ gap: 16 }} key={intruder.id}>
                <SecureImg className="avatar big pop" alt="" path={intruder.has_snapshot ? `/api/events/${intruder.id}/snapshot.jpg` : null} fallback="?" />
                <div className="col grow" style={{ gap: 4 }}>
                  <h1 style={{ fontSize: 26 }}>{t("live.unknown_person")}</h1>
                  <span className="small" style={{ color: "var(--danger)", fontWeight: 600 }}>{t(`rule.${intruder.rule}`)}</span>
                </div>
              </div>
              <dl className="kv">
                <dt>{t("live.camera")}</dt><dd>{intruder.camera_name}{intruder.zone_name ? ` · ${intruder.zone_name}` : ""}</dd>
                <dt>{t("live.seen_at")}</dt><dd className="mono">{timeOf(intruder.ts, lang)}</dd>
              </dl>
              <button className="btn primary" onClick={() => go("events")}>{t("live.open_event")}</button>
            </>
          ) : !last ? <p className="empty">{t("live.nothing_yet")}</p> : (
            <>
              <div className="row" style={{ gap: 16 }} key={last.id}>
                <SecureImg className="avatar big pop" alt={last.person_name}
                  path={person?.samples?.[0] ? `/api/samples/${person.samples[0].id}/image` : null} fallback={initials(last.person_name)} />
                <div className="col grow" style={{ gap: 4 }}>
                  <h1 style={{ fontSize: 26 }}>{last.person_name}</h1>
                  <span className="small mute">{catLabel(t, settings?.site_mode, last.category || person?.category || "")}{person?.room ? ` · ${t("people.room")} ${person.room}` : ""}</span>
                </div>
              </div>
              <div className="col" style={{ gap: 8 }}>
                <div className="row between"><span className="small mute">{t("live.confidence")}</span><span className="mono" style={{ fontSize: 20 }}>{pct}%</span></div>
                <div className="meter" role="img" aria-label={`${pct}%`}><i style={{ width: `${pct}%` }} /></div>
              </div>
              <dl className="kv">
                <dt>{t("live.camera")}</dt><dd>{last.camera_name}{last.zone_name ? ` · ${last.zone_name}` : ""}</dd>
                <dt>{t("live.seen_at")}</dt><dd className="mono">{timeOf(last.ts, lang)}</dd>
              </dl>
              <button className="btn primary" onClick={() => go("people", { open: last.person_id })}>{t("live.open_profile")}</button>
            </>
          )}
          {events.length > 0 && (
            <ul className="recent" style={{ marginTop: "auto" }}>
              {events.slice(0, 5).map((e) => (
                <li key={e.id}>
                  <span className={`dot ${e.kind === "recognized" ? "on" : e.kind === "alert" ? "off" : "wait"}`} />
                  <span className="grow ellipsis"><b>{e.person_name || t("live.unknown_person")}</b>{e.kind === "alert" ? ` · ${t(`rule.${e.rule}`)}` : ""}</span>
                  <span className="mono tiny mute">{timeOf(e.ts, lang)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <div className="bento stagger">
        <section className="glass panel col" style={{ flex: "1 1 100%", minWidth: 0, gap: 14 }} aria-label={t("live.cameras")}>
          <div className="row between wrap">
            <h2 style={{ fontSize: 17 }}>{t("live.cameras")}</h2>
            {cameras && cameras.length > 0 && (
              <span className="chip plain">{t("live.cams_online", { n: cameras.filter((c) => c.status === "online").length, total: cameras.length })}</span>
            )}
          </div>
          {cameras && cameras.length === 0 ? <p className="small mute">{t("live.no_cameras")}</p> : (
            <div className="cam-list">
              {cameras?.map((c) => (
                <CamTile key={c.id} camera={c} active={c.id === selected} zone={zones.find((z) => z.id === c.zone_id)?.name ?? ""}
                  onPick={() => setSelected(c.id)} />
              ))}
            </div>
          )}
          <p className="tiny mute">{t("live.cams_hint")}</p>
        </section>

      </div>
    </>
  );
}

function Kpi({ tone, icon, label, value, total, onClick }: { tone: string; icon: string; label: string; value?: number; total?: number; onClick?: () => void }) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag className={`kpi glass tone-${tone}`} onClick={onClick} type={onClick ? "button" : undefined}>
      <span className="kpi-icon"><Icon name={icon} size={20} /></span>
      <span className="kpi-text">
        <span className="kpi-label">{label}</span>
        <b className="kpi-value"><CountUp value={value} />{total != null && <small>/{total}</small>}</b>
      </span>
    </Tag>
  );
}
