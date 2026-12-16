import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Build } from "./api";
import BuildExceptions from "./BuildExceptions.vue";

let app: App | undefined;
const pending: Build = {
  work_order: "BUILD-001", status: "return_pending", can_cancel: true, return_revision: "inspected-version",
  components: [{ item_code: "GPU", quantity: 1, serials: ["GPU-1"] }],
  failures: [], shortages: [],
};
function check(input: HTMLInputElement) {
  input.checked = true;
  input.dispatchEvent(new Event("change", { bubbles: true }));
}
function setup(initial: Build = pending) {
  const build = ref(initial);
  const root = document.createElement("div");
  const run = async (action: () => Promise<unknown>) => { await action(); };
  app = createApp({ setup: () => () => h(BuildExceptions, { companyId: "company-a", build: build.value, busy: false, run }) });
  app.mount(root);
  const inspect = root.querySelector<HTMLInputElement>('[data-test="build-inspect"]')!;
  const confirm = root.querySelector<HTMLButtonElement>('[data-test="build-return"]')!;
  return { build, inspect, confirm };
}

describe("build return confirmation", () => {
  afterEach(() => { app?.unmount(); app = undefined; vi.restoreAllMocks(); });

  it("requires inspection again for a server revision change even if the visible items still match", async () => {
    const send = vi.spyOn(api, "confirmBuildReturn").mockResolvedValue({ status: 200, data: {} });
    const { build, inspect, confirm } = setup();
    expect(confirm.disabled).toBe(true);
    check(inspect);
    await nextTick();
    expect(confirm.disabled).toBe(false);
    build.value = { ...build.value, return_revision: "fresh-version" };
    await nextTick();
    expect(inspect.checked).toBe(false);
    expect(confirm.disabled).toBe(true);
    confirm.click();
    expect(send).not.toHaveBeenCalled();
    check(inspect);
    await nextTick();
    confirm.click();
    expect(send).toHaveBeenCalledOnce();
    expect(send).toHaveBeenCalledWith({ company_id: "company-a", work_order: "BUILD-001", inspected: true,
      return_revision: "fresh-version" });
  });

  it("does not add a revision to the request when connected to a legacy fixture", async () => {
    const send = vi.spyOn(api, "confirmBuildReturn").mockResolvedValue({ status: 200, data: {} });
    const { inspect, confirm } = setup({ ...pending, return_revision: undefined });
    check(inspect);
    await nextTick();
    confirm.click();
    expect(send).toHaveBeenCalledWith({ company_id: "company-a", work_order: "BUILD-001", inspected: true });
  });
});
