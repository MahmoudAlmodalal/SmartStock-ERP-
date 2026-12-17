import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import AssemblyInspectionStatus from "./AssemblyInspectionStatus.vue";
import { api, type AssemblyInspection } from "./api";

const blank = { work_order: "FIXTURE-WORK", can_record: true, latest: null };
const latest = (device_serial: string): AssemblyInspection => ({ ...blank, latest: {
  device_serial, inspection_id: "fixture-inspection", passed: false, recorded_at: "2026-12-17", checks: [],
} });
let app: App | undefined;
let host: HTMLDivElement;
const flush = async () => { for (let n = 0; n < 8; n++) await nextTick(); };
const el = <T extends HTMLElement>(name: string) =>
  host.querySelector<T>('[data-test="assembly-inspection-' + name + '"]')!;
function mount() {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp(AssemblyInspectionStatus, { companyId: "fixture-company", orderId: "fixture-order" });
  app.mount(host);
}
function fill(node: HTMLInputElement | HTMLSelectElement, value: string) {
  node.value = value;
  node.dispatchEvent(new Event(node.tagName === "SELECT" ? "change" : "input"));
}
async function fillChecklist() {
  for (const row of host.querySelectorAll("[data-check]")) {
    fill(row.querySelector("select")!, "pass");
    fill(row.querySelector("input")!, "FIXTURE-OBSERVATION");
  }
  await flush();
}
afterEach(() => { app?.unmount(); host?.remove(); vi.restoreAllMocks(); });

describe("assembly device inspection after refresh", () => {
  it("does not send observations for an obsolete label or carry them into a new checklist", async () => {
    const read = vi.spyOn(api, "latestAssemblyInspection").mockResolvedValueOnce(blank).mockResolvedValueOnce(latest("CURRENT"));
    const write = vi.spyOn(api, "recordAssemblyInspection");
    mount();
    await flush();
    el<HTMLButtonElement>("record").click();
    await flush();
    fill(el<HTMLInputElement>("serial"), "OLD");
    await fillChecklist();
    expect(el<HTMLButtonElement>("save").disabled).toBe(false);
    el<HTMLButtonElement>("refresh").click();
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    expect(el<HTMLInputElement>("serial").value).toBe("OLD");
    expect(el<HTMLButtonElement>("save").disabled).toBe(true);
    el<HTMLFormElement>("form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(write).not.toHaveBeenCalled();
    expect(el("label-conflict")?.getAttribute("role")).toBe("alert");
    el<HTMLButtonElement>("restart").click();
    await flush();
    expect(el<HTMLInputElement>("serial").value).toBe("CURRENT");
    expect(el<HTMLInputElement>("evidence").value).toBe("");
    expect(el<HTMLSelectElement>("result").value).toBe("");
    expect(el<HTMLButtonElement>("save").disabled).toBe(true);
  });

  it("keeps unsent evidence if the refreshed label matches the scanned device", async () => {
    vi.spyOn(api, "latestAssemblyInspection").mockResolvedValueOnce(blank).mockResolvedValueOnce(latest("SAME"));
    mount();
    await flush();
    el<HTMLButtonElement>("record").click();
    await flush();
    fill(el<HTMLInputElement>("serial"), "SAME");
    await fillChecklist();
    el<HTMLButtonElement>("refresh").click();
    await flush();
    expect(el<HTMLInputElement>("serial").value).toBe("SAME");
    expect(el<HTMLInputElement>("evidence").value).toBe("FIXTURE-OBSERVATION");
    expect(el<HTMLButtonElement>("save").disabled).toBe(false);
    expect(el("label-conflict")).toBeNull();
  });
});
