import { describe, expect, it } from "vitest";
import { formatRoute, parseRoute } from "./route";
import { isDark } from "./theme";

const ID = "a0000000-0000-4000-8000-000000000001";

describe("route", () => {
  it("round-trips company and view", () => {
    expect(parseRoute(formatRoute({ companyId: ID, view: "stock" }))).toEqual({ companyId: ID, view: "stock" });
  });
  it("round-trips the warehouse view", () => {
    expect(parseRoute(formatRoute({ companyId: ID, view: "warehouse" }))).toEqual({ companyId: ID, view: "warehouse" });
  });
  it("round-trips a converted quote's exact order reference only for the orders view", () => {
    const reference = "12345678-90ab-4cde-8123-123456789abc";
    const route = { companyId: ID, view: "orders" as const, orderReference: reference };
    expect(parseRoute(formatRoute(route))).toEqual(route);
    expect(parseRoute(`#/${ID}/orders/${reference.toUpperCase()}`)).toEqual(route);
    expect(parseRoute(`#/${ID}/orders/invalid`)).toEqual({ companyId: ID, view: "orders" });
    expect(formatRoute({ ...route, view: "stock" })).toBe(`#/${ID}/stock`);
  });
  it("falls back for junk", () => {
    expect(parseRoute("#/not-a-company/other")).toEqual({ companyId: "", view: "receiving" });
    expect(parseRoute("")).toEqual({ companyId: "", view: "receiving" });
  });
  it("writes no hash without a company", () => {
    expect(formatRoute({ companyId: "", view: "stock" })).toBe("");
  });
});

describe("theme", () => {
  it("follows the system only in system mode", () => {
    expect(isDark("system", true)).toBe(true);
    expect(isDark("light", true)).toBe(false);
    expect(isDark("dark", false)).toBe(true);
  });
});
