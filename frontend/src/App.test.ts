import { createApp } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App.vue";
import { api, type Context } from "./api";

const first = "a0000000-0000-4000-8000-000000000001";
const second = "a0000000-0000-4000-8000-000000000002";
const stale = "a0000000-0000-4000-8000-000000000003";
const companies = [
  { company_id: first, name: "Fixture Company A", role: "Viewer" },
  { company_id: second, name: "Fixture Company B", role: "Viewer" },
];

afterEach(() => {
  window.history.replaceState(null, "", "/");
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("initial company selection", () => {
  it.each([
    ["uses the saved company when the query is invalid", "?company=invalid", second, second],
    ["uses a valid query when the hash is stale", `?company=${second}#/${stale}/receiving`, first, second],
    ["prefers a valid hash over the query and saved company", `?company=${second}#/${first}/receiving`, second, first],
    ["uses the first company when all hints are stale", `?company=${stale}`, stale, first],
  ])("%s", async (_label, url, saved, expected) => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: vi.fn() }));
    vi.stubGlobal("scrollTo", vi.fn());
    window.history.replaceState(null, "", "/" + url);
    localStorage.setItem("smartstock:company", saved);
    const context = vi.spyOn(api, "context").mockImplementation(async (companyId) => {
      const response: Context = { user: { login: "fixture", name: "Fixture" }, companies, capabilities: [] };
      return companyId ? { ...response, company_id: companyId } : response;
    });
    vi.spyOn(api, "locations").mockResolvedValue({ locations: [], total: 0 });
    vi.spyOn(api, "balances").mockResolvedValue({ balances: [], page: 1, page_size: 100, total: 0 });
    vi.spyOn(api, "movements").mockResolvedValue({ movements: [], page: 1, page_size: 10, total: 0 });
    const listeners = vi.spyOn(window, "addEventListener");
    const root = document.createElement("div");
    const app = createApp(App);
    app.mount(root);
    try {
      await vi.waitFor(() => {
        const select = root.querySelector<HTMLSelectElement>('[data-test="company"]');
        expect(select?.value).toBe(expected);
      });
      expect(context.mock.calls).toEqual([[], [expected]]);
    } finally {
      app.unmount();
      for (const [type, listener, options] of listeners.mock.calls) {
        window.removeEventListener(type, listener, options);
      }
    }
  });
});
