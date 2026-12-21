import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ApiError, imageUrl, type Role, type Settings, type User } from "./api";
import type { Lang } from "./i18n";

export interface Ctx {
  user: User;
  lang: Lang;
  t: (key: string, vars?: Record<string, string | number>) => string;
  can: (role: Role) => boolean;
  toast: (text: string, kind?: "info" | "alert") => void;
  settings: Settings | null;
  reloadSettings: () => void;
  go: (page: string, arg?: unknown) => void;
}
export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

export function errorText(e: unknown, t: Ctx["t"]): string {
  if (e instanceof ApiError) {
    if (e.status === 403) return t("err.forbidden");
    for (const k of [`err.${e.code}`, `enr.${e.code}`]) {
      const s = t(k);
      if (s !== k) return s;
    }
  }
  return t("err.generic");
}

const PATHS: Record<string, ReactNode> = {
  live: <><rect x="3" y="6" width="13" height="12" rx="3" /><path d="M16 10l5-3v10l-5-3" /></>,
  people: <><circle cx="12" cy="8" r="4" /><path d="M4 20c1.5-4 4.5-6 8-6s6.500 2 8 6" /></>,
  cameras: <><rect x="3" y="3" width="7" height="7" rx="2" /><rect x="14" y="3" width="7" height="7" rx="2" /><rect x="3" y="14" width="7" height="7" rx="2" /><rect x="14" y="14" width="7" height="7" rx="2" /></>,
  events: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  accounts: <path d="M12 3l8 3v6c0 4.500-3.200 7.800-8 9-4.800-1.200-8-4.500-8-9V6l8-3z" />,
  settings: <><path d="M4 7h10M18 7h2M4 17h2M10 17h10" /><circle cx="16" cy="7" r="2" /><circle cx="8" cy="17" r="2" /></>,
  globe: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c2.500 2.600 3.800 5.600 3.800 9s-1.300 6.400-3.800 9c-2.500-2.600-3.800-5.600-3.800-9S9.500 5.600 12 3z" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.500 1.500M17.500 17.500L19 19M5 19l1.500-1.500M17.500 6.500L19 5" /></>,
  moon: <path d="M20 14.500A8 8 0 019.500 4a8 8 0 1010.500 10.500z" />,
  plus: <path d="M12 5v14M5 12h14" />,
  x: <path d="M6 6l12 12M18 6L6 18" />,
  search: <><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></>,
  webcam: <><circle cx="12" cy="10" r="6" /><circle cx="12" cy="10" r="2" /><path d="M7 21h10M12 16v5" /></>,
  upload: <path d="M12 16V4M7 9l5-5 5 5M4 20h16" />,
  passport: <><rect x="5" y="3" width="14" height="18" rx="2" /><circle cx="12" cy="10" r="3" /><path d="M9 17h6" /></>,
  scan: <><path d="M4 8V6a2 2 0 012-2h2M16 4h2a2 2 0 012 2v2M20 16v2a2 2 0 01-2 2h-2M8 20H6a2 2 0 01-2-2v-2" /><circle cx="12" cy="10.500" r="2.600" /><path d="M7.500 16.500c1-1.800 2.600-2.700 4.500-2.700s3.500.900 4.500 2.700" /></>,
  alert: <><path d="M12 4l9 16H3l9-16z" /><path d="M12 10v4M12 17v.500" /></>,
  check: <path d="M5 12.500l4.500 4.500L19 7.500" />,
  power: <><path d="M12 3v8" /><path d="M7.05 6.3a7.5 7.5 0 1 0 9.9 0" /></>,
  out: <path d="M10 5H6a2 2 0 00-2 2v10a2 2 0 002 2h4M15 8l4 4-4 4M19 12H9" />,
  trash: <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" />,
  chevron: <path d="M6 9l6 6 6-6" />,
  refresh: <><path d="M20 11a8 8 0 0 0-14.6-4.5L4 8" /><path d="M4 3v5h5" /><path d="M4 13a8 8 0 0 0 14.6 4.5L20 16" /><path d="M20 21v-5h-5" /></>,
  arrow: <path d="M5 12h14M13 6l6 6-6 6" />,
  left: <path d="M15 6l-6 6 6 6" />,
  right: <path d="M9 6l6 6-6 6" />,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>,
  download: <><path d="M12 4v11M7 10.5l5 5 5-5" /><path d="M5 19.5h14" /></>,
  edit: <><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4z" /><path d="M13.5 6.5l4 4" /></>,
  eye: <><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" /><circle cx="12" cy="12" r="3" /></>,
  userx: <><circle cx="10" cy="8" r="3.6" /><path d="M3.5 19.5c.7-3.6 3.3-5.6 6.5-5.6 1.4 0 2.700.4 3.700 1.100" /><path d="M16.5 15.5l4 4M20.5 15.5l-4 4" /></>,
  usercheck: <><circle cx="10" cy="8" r="3.6" /><path d="M3.5 19.5c.7-3.6 3.3-5.6 6.5-5.6 1.4 0 2.700.4 3.700 1.100" /><path d="M15.5 17.5l2 2 3.5-4" /></>,
  siren: <><path d="M6 18v-5a6 6 0 0112 0v5" /><path d="M4 18h16v3H4z" /><path d="M12 3v2M4.2 6.2l1.4 1.4M19.8 6.2l-1.4 1.4" /></>,
  staff: <><circle cx="9" cy="8" r="3.2" /><path d="M3.5 19c.6-3.4 2.8-5.2 5.5-5.2s4.9 1.8 5.5 5.2" /><path d="M16 11.5l1.6 1.6 3.2-3.4" /></>,
};
/** The Nobatçy mark: a shield with an open eye on the console's teal tile, the same as the program's icon. */
/** A number that rolls to its new value instead of jumping (respects "reduce motion"). */
export function CountUp({ value, ms = 700 }: { value: number | null | undefined; ms?: number }) {
  const [shown, setShown] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    if (value == null) return;
    const start = from.current, end = value, t0 = performance.now();
    if (start === end || matchMedia("(prefers-reduced-motion: reduce)").matches) { from.current = end; setShown(end); return; }
    let raf = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - k, 3);
      const v = Math.round(start + (end - start) * e);
      setShown(v);
      if (k < 1) raf = requestAnimationFrame(step); else from.current = end;
    };
    raf = requestAnimationFrame(step);
    return () => { cancelAnimationFrame(raf); from.current = end; };
  }, [value, ms]);
  return <>{value == null ? "–" : shown}</>;
}

export function Logo({ size = 44 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 120 120" aria-hidden="true" style={{ flex: "none", display: "block" }}>
      <defs>
        <linearGradient id="nb-t" x1="0" y1="0" x2="0.35" y2="1"><stop offset="0" stopColor="#1f8299" /><stop offset="1" stopColor="#093c48" /></linearGradient>
        <linearGradient id="nb-g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#d6a462" /><stop offset="1" stopColor="#b47c3c" /></linearGradient>
        <linearGradient id="nb-l" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#fff" stopOpacity="0.32" /><stop offset="0.5" stopColor="#fff" stopOpacity="0" /></linearGradient>
      </defs>
      <rect width="120" height="120" rx="32" fill="url(#nb-t)" />
      <rect width="120" height="120" rx="32" fill="url(#nb-l)" />
      <g transform="translate(20.4 20.4) scale(0.66)">
        <path d="M60 7 L103 21 Q106 22 106 26 V57 C106 86 87 105 60 115 C33 105 14 86 14 57 V26 Q14 22 17 21 Z" fill="#fff" />
        <path d="M27 61 Q60 30 93 61 Q60 92 27 61 Z" fill="#0e5566" />
        <circle cx="60" cy="61" r="14" fill="url(#nb-g)" />
        <circle cx="60" cy="61" r="5.5" fill="#093c48" />
        <circle cx="64.5" cy="56.5" r="2.6" fill="#fff" opacity="0.9" />
      </g>
    </svg>
  );
}

export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{PATHS[name]}</svg>
  );
}

/** Segmented control whose selection is a glass bubble that springs between options. */
export function Seg<T extends string>({ value, options, onChange, nav, label }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; nav?: boolean; label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x: 0, w: 0, y: 0, h: 0 });
  const measure = useCallback(() => {
    const el = ref.current?.querySelector<HTMLElement>('[data-on="1"]');
    if (!el) return;
    const next = { x: el.offsetLeft, w: el.offsetWidth, y: el.offsetTop, h: el.offsetHeight };
    setPos((p) => (p.x === next.x && p.w === next.w && p.y === next.y && p.h === next.h ? p : next));
  }, []);
  const labels = options.map((o) => String(o.value)).join("|");
  useLayoutEffect(measure, [value, labels, measure]);
  useEffect(() => {
    // The labels change width with the language (and when the font arrives), which moves the chosen
    // option without changing it: watch every option's size, not only the window's.
    const box = ref.current;
    if (!box) return;
    const ro = new ResizeObserver(() => measure());
    ro.observe(box);
    box.querySelectorAll<HTMLElement>("button, a, [data-on]").forEach((b) => ro.observe(b));
    window.addEventListener("resize", measure);
    void document.fonts?.ready.then(measure);
    return () => { ro.disconnect(); window.removeEventListener("resize", measure); };
  }, [labels, measure]);
  return (
    <div className="seg" ref={ref} role={nav ? "navigation" : "group"} aria-label={label}>
      <span className="bubble" style={{ transform: `translate(${pos.x}px, ${pos.y - 4}px)`, width: pos.w, height: pos.h || undefined, opacity: pos.w ? 1 : 0 }} />
      {options.map((o) => (
        <button key={o.value} type="button" data-on={o.value === value ? "1" : "0"} onClick={() => onChange(o.value)}
          {...(nav ? { "aria-current": o.value === value ? ("page" as const) : undefined } : { "aria-pressed": o.value === value })}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <label className="row between" style={{ gap: 16, fontSize: 14 }}>
      <span>{label}</span>
      <button type="button" className="switch" role="switch" aria-checked={checked} aria-label={label} disabled={disabled}
        onClick={() => onChange(!checked)} />
    </label>
  );
}

export function Field({ label, children, hint, plain }: { label: string; children: ReactNode; hint?: string; plain?: boolean }) {
  // ``plain`` is for controls that are not a single input (the drop-down): a <label> would forward clicks to them.
  const Tag = plain ? "div" : "label";
  return (
    <Tag className="field">
      <span>{label}</span>
      {children}
      {hint && <span className="tiny">{hint}</span>}
    </Tag>
  );
}

/** Drop-down in the same glass style as the language menu of the top bar. */
export function Select<T extends string | number>({ value, options, onChange, label, pill, disabled }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string;
  /** Content of a compact round trigger (icon + short text) instead of the full-width field. */
  pill?: ReactNode; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [inline, setInline] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  // In a short dialog the list would be cut off at the dialog's edge: there it opens in the flow
  // of the form instead, and the dialog grows with it.
  useLayoutEffect(() => {
    if (!open) { setInline(false); return; }
    const menu = root.current?.querySelector<HTMLElement>(".menu");
    const box = root.current?.closest<HTMLElement>(".modal-body");
    if (menu && box && menu.getBoundingClientRect().top + menu.scrollHeight > box.getBoundingClientRect().bottom - 8) setInline(true);
  }, [open]);
  useEffect(() => { if (inline) root.current?.querySelector<HTMLElement>(".menu")?.scrollIntoView({ block: "nearest" }); }, [inline]);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();  // close only the list, not the dialog around it
        setOpen(false);
        root.current?.querySelector<HTMLElement>("button")?.focus();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const items = Array.from(root.current?.querySelectorAll<HTMLElement>('[role="option"]') ?? []);
        const i = items.indexOf(document.activeElement as HTMLElement);
        items[(i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
      }
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key, true);
    root.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus({ preventScroll: true });
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", key, true); };
  }, [open]);
  const current = options.find((o) => o.value === value);
  return (
    <div className="select" ref={root}>
      <button type="button" className={pill ? "btn round" : "input select-trigger"} aria-haspopup="listbox" aria-expanded={open}
        aria-label={label} disabled={disabled} onClick={() => setOpen(!open)}>
        {pill ?? <span className="ellipsis">{current?.label ?? "–"}</span>}
        {!pill && <Icon name="chevron" size={18} />}
      </button>
      {open && (
        <div className={`menu glass pop${pill ? "" : " wide"}${inline ? " inline" : ""}`} role="listbox" aria-label={label}>
          {options.map((o) => (
            <button key={String(o.value)} type="button" role="option" aria-selected={o.value === value}
              onClick={() => { onChange(o.value); setOpen(false); }}>{o.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export function Modal({ title, onClose, children, wide, footer }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean; footer?: ReactNode }) {
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    // Escape closes only the dialog on top.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const all = document.querySelectorAll(".scrim");
      if (all[all.length - 1] === node.current) { e.stopPropagation(); close.current(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const node = useRef<HTMLDivElement>(null);
  // Rendered at the top of the page: a dialog opened from inside another dialog must not be trapped in its box.
  return createPortal(
    <div className="scrim" ref={node} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal glass${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="row between modal-head">
          <h2 style={{ fontSize: 22 }}>{title}</h2>
          <button className="btn icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="row wrap modal-foot">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** An image behind the login: fetched with the token, shown from memory. */
export function SecureImg({ path, className, alt, fallback }: { path: string | null; className?: string; alt: string; fallback?: ReactNode }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    setUrl(null);
    if (path) imageUrl(path).then((u) => { made = u; alive ? setUrl(u) : URL.revokeObjectURL(u); }).catch(() => undefined);
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [path]);
  if (!url) {
    // No photo: initials on a soft colour of their own, the same for the same name every time.
    let h = 0;
    for (const ch of alt || String(fallback ?? "")) h = (h * 31 + ch.charCodeAt(0)) % 360;
    return <div className={`${className ?? ""} initials`} aria-label={alt} style={{ ["--h" as string]: h }}>{fallback}</div>;
  }
  return <img className={className} src={url} alt={alt} />;
}

export function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]?.toUpperCase() ?? "").join("");
}

// Chromium has no Turkmen dates, so Turkmen month and day names live here.
const TK_MONTHS = ["Ýanwar", "Fewral", "Mart", "Aprel", "Maý", "Iýun", "Iýul", "Awgust", "Sentýabr", "Oktýabr", "Noýabr", "Dekabr"];
const TK_MONTHS_SHORT = ["Ýan", "Few", "Mar", "Apr", "Maý", "Iýn", "Iýl", "Awg", "Sen", "Okt", "Noý", "Dek"];
const TK_DAYS = ["Ýekşenbe", "Duşenbe", "Sişenbe", "Çarşenbe", "Penşenbe", "Anna", "Şenbe"];
const TK_DAYS_SHORT = ["Ýek", "Duş", "Siş", "Çar", "Pen", "Ann", "Şen"];
const pad = (n: number) => String(n).padStart(2, "0");
const hms = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;

export function timeOf(iso: string, lang: string): string {
  const d = new Date(iso);
  if (lang === "tk") return hms(d);
  return d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
export function dateTimeOf(iso: string, lang: string): string {
  const d = new Date(iso);
  if (lang === "tk") return `${pad(d.getDate())} ${TK_MONTHS_SHORT[d.getMonth()]}, ${hms(d)}`;
  return d.toLocaleString(lang, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
export function fullDateTimeOf(iso: string, lang: string): string {
  const d = new Date(iso);
  if (lang === "tk") return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${hms(d)}`;
  return d.toLocaleString(lang);
}
export function monthYearOf(d: Date, lang: string): string {
  if (lang === "tk") return `${TK_MONTHS[d.getMonth()]} ${d.getFullYear()}`;
  return d.toLocaleDateString(lang, { month: "long", year: "numeric" });
}
export function dayWeekdayOf(d: Date, lang: string): string {
  if (lang === "tk") return `${d.getDate()} ${TK_DAYS_SHORT[d.getDay()]}`;
  return d.toLocaleDateString(lang, { day: "numeric", weekday: "short" });
}
export function longDayOf(d: Date, lang: string): string {
  if (lang === "tk") return `${d.getDate()} ${TK_MONTHS[d.getMonth()]}, ${TK_DAYS[d.getDay()]}`;
  return d.toLocaleDateString(lang, { day: "numeric", month: "long", weekday: "long" });
}
export function weekdayShortOf(d: Date, lang: string): string {
  if (lang === "tk") return TK_DAYS_SHORT[d.getDay()];
  return d.toLocaleDateString(lang, { weekday: "short" });
}

export function beep() {
  try {
    const ctx = new AudioContext();
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, ctx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.45);
    o.connect(g).connect(ctx.destination);
    o.start();
    o.stop(ctx.currentTime + 0.5);
    o.onended = () => ctx.close();
  } catch { /* audio is optional */ }
}
