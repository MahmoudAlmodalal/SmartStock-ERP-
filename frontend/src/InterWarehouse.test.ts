import { createApp, h, nextTick } from "vue";
import { describe, expect, it, vi } from "vitest";
import * as api from "./api";
import InterWarehouse from "./InterWarehouse.vue";

describe("inter-warehouse operator", () => {
  it("shows separate source and destination when shelves share the same code", async () => {
    const host = document.createElement("div");
    const rpc = vi.spyOn(api, "call").mockImplementation(async (_method, name) => ({
      status: 200,
      data: name === "list_transfers" ? { transfers: [] } : {
        source: { name: "West", locations: [{ name: "src", location_code: "A" }] },
        destination: { name: "East", locations: [{ name: "dst", location_code: "A" }] }
      }
    }));
    const app = createApp({ render: () => h(InterWarehouse, { companyId: "co", login: "user", locale: "en" }) });
    try {
      app.mount(host);
      for (let i = 0; i < 8; i++) await nextTick();
      const shelves = host.querySelectorAll("select");
      expect(shelves.length).toBe(2);
      expect(shelves[0].textContent).toContain("West · A");
      expect(shelves[1].textContent).toContain("East · A");
      expect(rpc).not.toHaveBeenCalledWith("POST", expect.anything(), expect.anything());
    } finally {
      app.unmount();
      rpc.mockRestore();
    }
  });
});
