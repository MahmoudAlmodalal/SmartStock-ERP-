export type View = "home" | "receiving" | "stock" | "warehouse" | "members" | "catalog" | "orders" | "finance" | "reports" | "quotes" | "repairs" | "blindCount" | "pos";
export const VIEWS: View[] = ["home", "stock", "receiving", "warehouse", "catalog", "orders", "quotes", "repairs", "finance", "reports", "members", "blindCount", "pos"];
export interface Route { companyId: string; view: View; orderReference?: string }
const quoteReference = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Orders optionally carry the source quote UUID: #/<company-id>/orders/<reference>. */
export function parseRoute(hash: string): Route {
  const [, companyId = "", view = "", reference = ""] = hash.split("?")[0].replace(/^#/, "").split("/");
  const route: Route = {
    companyId: /^[0-9a-f-]{36}$/i.test(companyId) ? companyId : "",
    view: VIEWS.includes(view as View) ? (view as View) : "home",
  };
  if (route.companyId && route.view === "orders" && quoteReference.test(reference)) {
    route.orderReference = reference.toLowerCase();
  }
  return route;
}

export function formatRoute(route: Route): string {
  if (!route.companyId) return "";
  const reference = route.view === "orders" && route.orderReference && quoteReference.test(route.orderReference)
    ? `/${route.orderReference.toLowerCase()}` : "";
  return `#/${route.companyId}/${route.view}${reference}`;
}
