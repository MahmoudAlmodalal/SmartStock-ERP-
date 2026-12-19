import { computed, ref } from "vue";
import ar from "./locales/ar";
import de from "./locales/de";
import en from "./locales/en";

export type Locale = "de" | "en" | "ar";
export const LOCALES: { code: Locale; label: string }[] = [
  { code: "de", label: "Deutsch" },
  { code: "en", label: "English" },
  { code: "ar", label: "العربية" },
];
const messages = { de, en, ar } as const;
const STORAGE_KEY = "smartstock:locale";

/** Stored choice first, then the browser language, then German. */
export function pickLocale(stored: string | null, browser: readonly string[]): Locale {
  const supported = (value: string | null | undefined): Locale | null => {
    const base = value?.toLowerCase().split("-")[0];
    return base === "de" || base === "en" || base === "ar" ? base : null;
  };
  return supported(stored) ?? browser.map(supported).find(Boolean) ?? "de";
}

export const locale = ref<Locale>("de");

export function applyLocale(next: Locale, doc: Document = document, storage?: Storage) {
  locale.value = next;
  doc.documentElement.lang = next;
  doc.documentElement.dir = next === "ar" ? "rtl" : "ltr";
  storage?.setItem(STORAGE_KEY, next);
}

export function initLocale() {
  applyLocale(pickLocale(localStorage.getItem(STORAGE_KEY), navigator.languages ?? [navigator.language]));
}

function lookup(tree: unknown, path: string): string {
  const value = path.split(".").reduce<any>((node, key) => node?.[key], tree);
  return typeof value === "string" ? value : path;
}

export function translate(code: Locale, path: string, params: Record<string, string | number> = {}): string {
  return lookup(messages[code], path).replace(/\{(\w+)\}/g, (_, key) => String(params[key] ?? ""));
}

export const t = (path: string, params: Record<string, string | number> = {}) =>
  translate(locale.value, path, params);

export const numberFormat = computed(() => new Intl.NumberFormat(locale.value));
export const movementQuantityFormat = computed(() => new Intl.NumberFormat(locale.value, { signDisplay: "exceptZero", maximumFractionDigits: 8 }));
export const dateFormat = computed(
  () => new Intl.DateTimeFormat(locale.value, { dateStyle: "short", timeStyle: "short", timeZone: "UTC" }),
);

export function movementTimeLabel(utc: string, site?: string) {
  const parts = site?.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}([+-]\d{2}:\d{2})$/);
  return parts ? `${parts[1]} ${parts[2]} ${parts[3]}` : dateFormat.value.format(new Date(utc)) + " UTC";
}
