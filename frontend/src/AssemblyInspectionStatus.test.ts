import { createApp, nextTick, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import AssemblyInspectionStatus from "./AssemblyInspectionStatus.vue";
import { api, ApiError, type AssemblyInspection } from "./api";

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

it.each([["network", 0], ["unknown", 503]] as const)(
  "keeps and exactly replays a failed inspection after %s (%s)", async (code, status) => {
    const read = vi.spyOn(api, "latestAssemblyInspection").mockResolvedValueOnce(blank)
      .mockRejectedValueOnce(new ApiError("server", 503, "Temporary history error"))
      .mockResolvedValueOnce(latest("FIXTURE-DEVICE"));
    const write = vi.spyOn(api, "recordAssemblyInspection")
      .mockRejectedValueOnce(new ApiError(code, status, "Reply unavailable"))
      .mockResolvedValueOnce({ inspection_id: "fixture-inspection", passed: false });
    mount();
    await flush();
    el<HTMLButtonElement>("record").click();
    await flush();
    fill(el<HTMLInputElement>("serial"), "FIXTURE-DEVICE");
    await fillChecklist();
    fill(host.querySelector('[data-check="memory"] select')!, "fail");
    await flush();
    const submit = () => el<HTMLFormElement>("form").dispatchEvent(new Event("submit", { cancelable: true }));
    submit();
    await flush();
    expect(el<HTMLButtonElement>("retry")).not.toBeNull();
    expect(el<HTMLFormElement>("form").querySelector("fieldset")?.disabled).toBe(true);
    submit();
    await flush();
    expect(write).toHaveBeenCalledTimes(1);
    el<HTMLButtonElement>("retry").click();
    await flush();
    expect(write).toHaveBeenCalledTimes(2);
    expect(write.mock.calls[1][0]).toEqual(write.mock.calls[0][0]);
    expect(write.mock.calls[0][0]).toMatchObject({ company_id: "fixture-company", order_id: "fixture-order",
      device_serial: "FIXTURE-DEVICE", checks: expect.arrayContaining([{ check: "memory", result: "fail",
        evidence_reference: "FIXTURE-OBSERVATION" }]) });
    expect(el("confirmed").textContent).toContain("fixture-inspection");
    el<HTMLButtonElement>("refresh").click();
    await flush();
    expect(read.mock.calls).toEqual(Array.from({ length: 3 }, () => ["fixture-company", "fixture-order"]));
    expect(write).toHaveBeenCalledTimes(2);
  },
);

describe("assembly device inspection after refresh", () => {
  it("requires fresh observations after a failure, including previously passed checks", async () => {
    const previous = latest("SAME");
    previous.latest!.checks = [
      { check: "memory", result: "fail", evidence_reference: "MEMORY-FAIL" },
      { check: "storage", result: "pass", evidence_reference: "fixture-observation" },
    ];
    vi.spyOn(api, "latestAssemblyInspection").mockResolvedValue(previous);
    const write = vi.spyOn(api, "recordAssemblyInspection");
    mount();
    await flush();
    el<HTMLButtonElement>("record").click();
    await flush();
    await fillChecklist();
    expect(el<HTMLButtonElement>("save").disabled).toBe(true);
    expect(el("fresh-evidence").getAttribute("role")).toBe("alert");
    el<HTMLFormElement>("form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    expect(write).not.toHaveBeenCalled();
    for (const row of host.querySelectorAll("[data-check]"))
      fill(row.querySelector("input")!, "NEW-RUN");
    await flush();
    expect(el<HTMLButtonElement>("save").disabled).toBe(false);
    expect(el("fresh-evidence")).toBeNull();
  });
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
