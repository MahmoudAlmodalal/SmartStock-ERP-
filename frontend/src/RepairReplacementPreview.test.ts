import { createApp, h, nextTick, reactive, type App } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type RepairReplacementCandidate } from "./api";
import Preview from "./RepairReplacementPreview.vue";

const candidate: RepairReplacementCandidate = {
  slot: "MEMORY-2", observed_before_serial: "RAM-OLD", installed_serial: "RAM-NEW",
  before_check_id: "before", after_check_id: "after",
};
let app: App;
let host: HTMLDivElement;
let scope: { companyId: string; repairId: string; installationId: string };
const confirm = vi.fn();
const field = <T extends HTMLElement = HTMLElement>(id: string) =>
  host.querySelector<T>(`[data-test="repair-replacement-${id}"]`)!;
const flush = async () => { await Promise.resolve(); await nextTick(); };
const fill = (id: string, value: string) => {
  const input = field<HTMLInputElement>(id);
  input.value = value;
  input.dispatchEvent(new Event("input"));
};

function attest() {
  const checkbox = field<HTMLInputElement>("attest");
  expect(checkbox.disabled).toBe(false);
  checkbox.checked = true;
  checkbox.dispatchEvent(new Event("change"));
}

describe("repair replacement physical attestation", () => {
  beforeEach(() => {
    host = document.createElement("div");
    scope = reactive({ companyId: "company-a", repairId: "repair-a", installationId: "install-a" });
    confirm.mockClear();
    app = createApp({ render: () => h(Preview, { ...scope, button: "", input: "", disabled: false, onConfirm: confirm }) });
    app.mount(host);
  });
  afterEach(() => { app.unmount(); vi.restoreAllMocks(); });

  it("requires fresh attestation after a rescan or evidence reference change", async () => {
    vi.spyOn(api, "repairReplacementCandidates").mockResolvedValue({ repair_id: "repair-a", installation_id: "install-a", candidates: [candidate] });
    field("preview-open").click();
    await flush();
    field("select").click();
    await flush();
    expect(field<HTMLInputElement>("attest").disabled).toBe(true);
    fill("rescan", "RAM-OLD");
    fill("evidence", "REF-A");
    await flush();
    attest();
    await flush();
    expect(field<HTMLButtonElement>("save").disabled).toBe(false);
    fill("rescan", "OTHER");
    fill("rescan", "RAM-OLD");
    await flush();
    expect(field<HTMLInputElement>("attest").checked).toBe(false);
    expect(field<HTMLButtonElement>("save").disabled).toBe(true);
    attest();
    await flush();
    fill("evidence", "REF-B");
    field("form").dispatchEvent(new Event("submit"));
    await flush();
    expect(confirm).not.toHaveBeenCalled();
    expect(field<HTMLInputElement>("attest").checked).toBe(false);
    attest();
    await flush();
    field("form").dispatchEvent(new Event("submit"));
    expect(confirm).toHaveBeenCalledExactlyOnceWith({
      slot: "MEMORY-2", before_check_id: "before", after_check_id: "after",
      removed_serial: "RAM-OLD", evidence_reference: "REF-B",
    });
  });

  it("ignores observations received after the installation scope changes", async () => {
    let release!: (response: Awaited<ReturnType<typeof api.repairReplacementCandidates>>) => void;
    const read = vi.spyOn(api, "repairReplacementCandidates")
      .mockReturnValueOnce(new Promise(resolve => { release = resolve; }))
      .mockResolvedValueOnce({ repair_id: "repair-a", installation_id: "install-b", candidates: [] });
    field("preview-open").click();
    expect(read).toHaveBeenCalledExactlyOnceWith("company-a", "repair-a", "install-a");
    scope.installationId = "install-b";
    await flush();
    release({ repair_id: "repair-a", installation_id: "install-a", candidates: [candidate] });
    await flush();
    expect(field("preview-result")).toBeNull();
    expect(host.textContent).not.toContain("RAM-OLD");
    field("preview-open").click();
    await flush();
    expect(read).toHaveBeenLastCalledWith("company-a", "repair-a", "install-b");
    expect(field("preview-result")).not.toBeNull();
    expect(field("select")).toBeNull();
  });
  it("does not offer evidence echoed for a different installation", async () => {
    const read = vi.spyOn(api, "repairReplacementCandidates")
      .mockResolvedValueOnce({ repair_id: "repair-a", installation_id: "install-b", candidates: [candidate] })
      .mockResolvedValueOnce({ repair_id: "repair-a", installation_id: "install-a", candidates: [candidate] });
    field("preview-open").click();
    await flush();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    expect(field("select")).toBeNull();
    expect(confirm).not.toHaveBeenCalled();
    field("preview-open").click();
    await flush();
    expect(read.mock.calls).toEqual([["company-a", "repair-a", "install-a"], ["company-a", "repair-a", "install-a"]]);
    expect(field("select")).not.toBeNull();
  });

});
