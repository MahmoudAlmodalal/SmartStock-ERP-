import { computed } from "vue";
import type { InboxEvent } from "./api";
import { displayDate, locale, t } from "./i18n";

const relative = computed(() => new Intl.RelativeTimeFormat(locale.value === "ar" ? "ar-u-nu-latn" : locale.value));
const units = [["year",365],["month",30],["day",1],["hour",1/24],["minute",1/1440]] as const;

export function relativeTime(time: string, now: number) {
  const ms = now - Date.parse(time);
  if (!Number.isFinite(ms)) return "";
  for (const [unit, days] of units) {
    const count = Math.floor(ms / (days * 86400000));
    if (count >= 1) {
      const formatted = relative.value.format(-count, unit);
      return locale.value === "ar" ? formatted.replace(/^قبل /, "منذ ") : formatted;
    }
  }
  return t("inbox.now");
}

function readable(value?: string | null) {
  return value && !/[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}|\d{4}-\d\d-\d\dT\d\d:\d\d/i.test(value)
    ? value.trim() : "";
}

export function summary(e: InboxEvent) {
  const detail = readable(e.label);
  const withDetail = (text: string, name = detail) => name ? text + " · ⁨" + name + "⁩" : text;
  switch (e.kind) {
    case "order": {
      const customer = readable(e.customer);
      if (e.status === "imported") return customer ? withDetail(t("inbox.newOrder", { customer })) : withDetail(t("inbox.anonymous"));
      const state = t("portalOrderState." + e.status);
      return customer ? withDetail(t("inbox.order", { customer, state })) : withDetail(state);
    }
    case "repair": return withDetail(t("inbox.repair"));
    case "receipt": return withDetail(t("inbox.receipt"), readable(e.sku));
    case "purchase": return withDetail(t(e.status === "partial" ? "inbox.partial" : "inbox.draft"));
    case "lowStock": return withDetail(t("inbox.stock", { available: e.available!, minimum: e.minimum! }));
    case "quarantine": return withDetail(t("inbox.aged", { quantity: e.quantity! }));
    case "sync":
    case "export": {
      if (e.start && e.end) return withDetail(t(e.kind === "export" ? "inbox.prepared" : "inbox.rejected"),
        displayDate(e.start) + " – " + displayDate(e.end));
      if (e.status === "needs_reconciliation") return withDetail(t("inbox.unclear"));
      const reason = e.reason === "missing_account_mapping" ? t("missingAccountMapping")
        : e.reason === "closed_period" ? t("closedPeriod") : "";
      return withDetail([t("inbox.failed"), reason].filter(Boolean).join(" "));
    }
    default: return detail || t("activityInbox");
  }
}
