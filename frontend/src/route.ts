export type View = "receiving" | "stock" | "warehouse" | "members" | "catalog" | "orders" | "finance" | "reports" | "quotes" | "repairs";
export const VIEWS: View[] = ["receiving", "stock", "warehouse", "members", "catalog", "orders", "finance", "reports", "quotes", "repairs"];
export interface Route { companyId: string; view: View }

/** Hash routes look like #/<company-id>/<view>. Unknown or missing parts fall back to defaults. */
export function parseRoute(hash: string): Route {
  const [, companyId = "", view = ""] = hash.replace(/^#/, "").split("/");
  return {
    companyId: /^[0-9a-f-]{36}$/i.test(companyId) ? companyId : "",
    view: VIEWS.includes(view as View) ? (view as View) : "receiving",
  };
}

export function formatRoute(route: Route): string {
  return route.companyId ? `#/${route.companyId}/${route.view}` : "";
}
