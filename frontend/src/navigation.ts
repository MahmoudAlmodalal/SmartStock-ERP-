import { LayoutDashboard, Boxes, PackagePlus, Warehouse, BookOpen, ShoppingCart, FileText,
  Wrench, Wallet, ChartColumn, Users, ClipboardCheck, Store } from "@lucide/vue";
import { VIEWS, type View } from "./route";
import { t } from "./i18n";

export const icons = { home: LayoutDashboard, stock: Boxes, receiving: PackagePlus,
  warehouse: Warehouse, catalog: BookOpen, orders: ShoppingCart, quotes: FileText,
  repairs: Wrench, finance: Wallet, reports: ChartColumn, members: Users, blindCount: ClipboardCheck, pos: Store };
export const label = (view: View) => t("nav" + view[0].toUpperCase() + view.slice(1));

export function permitted(caps: string[], canBlindCount = false, canUsePos = false) {
  const members = caps.includes("manage_memberships") || caps.includes("manage_non_owner_memberships");
  const orders = caps.includes("manage_orders");
  const access: Record<View, boolean> = {
    home: true, stock: caps.includes("view_stock"), warehouse: caps.includes("view_stock"),
    receiving: caps.includes("receive_stock"), catalog: caps.includes("manage_catalog"),
    members, reports: members,
    orders: orders || ["configure_pc", "assemble_pc", "pick_orders", "dispatch_orders"].some(cap => caps.includes(cap)),
    quotes: orders, repairs: orders,
    finance: caps.includes("manage_invoices"), blindCount: canBlindCount, pos: canUsePos,
  };
  const views = VIEWS.filter(v => access[v]);
  // The first three destinations are visible without opening More on a phone.
  if (orders && !access.receiving) {
    views.splice(views.indexOf("orders"), 1);
    views.splice(2, 0, "orders");
  }
  return views;
}
