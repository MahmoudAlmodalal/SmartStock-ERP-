import type { Order, RepairDetail, SalesQuote } from "./api";
import { orderLabel, publicReference } from "./displayCode";
import { translate } from "./i18n";

export function internationalPhone(raw = "") {
  const number = raw.replace(/[٠-٩۰-۹]/g, d => String(d.charCodeAt(0) & 15))
    .replace(/[\s().-]/g, "").replace(/^00/, "+");
  // Legacy customer records may have lost the leading +. Confirm bare numbers.
  return /^\+[1-9]\d{6,14}$/.test(number) ? number.slice(1) : "";
}

export interface Summary {
  heading: string;
  reference: string;
  status: string;
  items: {name: string; quantity: number}[];
  total: string;
  currency: string;
}

export function quoteSummary(q: SalesQuote, today: string): Summary {
  return {
    heading: "عرض السعر", reference: q.quote_id,
    status: q.order_id ? "تم تحويله إلى طلب" : q.valid_until < today ? "منتهي الصلاحية" : "ساري المفعول",
    items: q.lines.map(l => ({name: l.sku, quantity: l.quantity})),
    total: q.total, currency: q.currency,
  };
}

export function orderSummary(o: Order): Summary | undefined {
  const pickup = o.status === "picked" && o.build?.status === "completed" && o.ready_for_pickup;
  if (!o.sale || (!pickup && o.status !== "confirmed")) return;
  return {
    heading: pickup ? "طلب التجميع" : "الطلب", reference: orderLabel(o) || publicReference(o.sales_order),
    status: pickup ? "جاهز للاستلام" : "تم تأكيد الطلب",
    items: o.lines.map(l => ({name: pickup && o.build?.finished_sku || l.seller_sku, quantity: l.quantity})),
    total: o.sale.total, currency: o.sale.currency,
  };
}

export function repairSummary(r: RepairDetail): Summary | undefined {
  if (!r.invoice || !r.invoice_summary) return;
  return {
    heading: "تذكرة الصيانة", reference: r.display_code || publicReference(r.repair_id),
    status: translate("ar", "repairStatus." + r.status),
    items: [{name: r.device, quantity: 1}, ...r.invoice_summary.items],
    total: r.invoice_summary.total, currency: r.invoice_summary.currency,
  };
}

const money = new Intl.NumberFormat("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const singleLine = (s: string) => s.replace(/[\r\n\u2028\u2029]+/g, " ").trim();

export function whatsappUrl(phone: string, s: Summary) {
  const message = [
    "مرحباً 👋", "تفاصيل " + s.heading + " من SmartStock", "",
    "رقم " + s.heading + ": " + singleLine(s.reference), "المنتجات والخدمات:",
    ...s.items.map(i => "• " + singleLine(i.name) + " × " + i.quantity), "",
    "الإجمالي: " + money.format(Number(s.total)) + " " + s.currency,
    "الحالة: " + s.status, "", "شكراً لتعاملكم معنا 🙏",
  ].join("\n");
  return "https://wa.me/" + phone + "?text=" + encodeURIComponent(message);
}
