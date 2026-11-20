/** What depends on the kind of site chosen at setup: the kinds of people it keeps and the kinds of zones it has. */
export type SiteMode = "hotel" | "market" | "bank";
export const SITE_MODES: SiteMode[] = ["hotel", "market", "bank"];

// Kept in step with the engine (rules.CATEGORIES, rules.kinds_for).
export const CATEGORIES: Record<SiteMode, string[]> = {
  hotel: ["guest", "staff", "vip", "visitor", "supplier", "watchlist"],
  market: ["customer", "vip", "staff", "supplier", "watchlist"],
  bank: ["customer", "vip", "staff", "security", "visitor", "supplier", "watchlist"],
};
export const KINDS: Record<SiteMode, string[]> = {
  hotel: ["normal", "guests", "vip", "staff"],
  market: ["normal", "sales", "checkout", "exit"],
  bank: ["normal", "vip", "staff", "vault"],
};
/** Whose arrivals and departures the staff attendance report keeps. */
export const WORKFORCE = ["staff", "security"];

export const siteOf = (mode: string | undefined): SiteMode => (mode === "market" || mode === "bank" ? mode : "hotel");

type T = (k: string, v?: Record<string, string | number>) => string;
/** A word that differs between sites ("VIP customer" in a bank, "VIP" in a hotel) falls back to the shared one. */
const pick = (t: T, specific: string, shared: string) => (t(specific) !== specific ? t(specific) : t(shared));
export const catLabel = (t: T, mode: string | undefined, c: string) => pick(t, `cat.${siteOf(mode)}.${c}`, `cat.${c}`);
export const kindLabel = (t: T, mode: string | undefined, k: string) => pick(t, `zonekind.${siteOf(mode)}.${k}`, `zonekind.${k}`);
