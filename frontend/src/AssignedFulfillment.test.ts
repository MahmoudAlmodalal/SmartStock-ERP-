import { createApp, nextTick, reactive } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import AssignedFulfillment from "./AssignedFulfillment.vue";
import Members from "./Members.vue";
import { permitted } from "./navigation";

const root = document.createElement("div");
const line = { sku: "RAM", name: "Memory", location_code: "A1", location_id: "loc", reservation_id: "r1", quantity: 1 };
const order = { order_id: "id", external_order_id: "S-1", status: "confirmed", lines: [line] };
const button = (key: string) => root.querySelector<HTMLButtonElement>(`[data-test="${key}"]`);
const flush = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
  await nextTick();
};
let app: ReturnType<typeof createApp>;
afterEach(() => {
  app?.unmount();
  vi.restoreAllMocks();
});

async function open(caps: string[]) {
  app = createApp(AssignedFulfillment, { companyId: "A", caps });
  app.mount(root);
  const input = root.querySelector<HTMLInputElement>("[data-test=assigned-reference]")!;
  input.value = " S-1 ";
  input.dispatchEvent(new Event("input"));
  await nextTick();
  root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
  await flush();
  expect(api.assignedPickList).toHaveBeenCalledWith("A", "S-1");
}

it("exposes the order workspace without finance, sales or repair controls", () => {
  for (const grant of ["pick_orders", "dispatch_orders"]) {
    const views = permitted([grant]);
    expect(views).toContain("orders");
    for (const view of ["finance", "quotes", "repairs", "members"]) expect(views).not.toContain(view);
  }
});

it("requires a serial and explicit confirmation before posting the exact reserved line", async () => {
  vi.spyOn(api, "assignedPickList").mockResolvedValue({ ...order, lines: [{ ...line, requires_serials: true }] });
  const post = vi.spyOn(api, "confirmPick").mockResolvedValue({ status: "picked" });
  await open(["pick_orders"]);
  expect(button("assigned-action")?.disabled).toBe(true);
  const serial = root.querySelector("textarea")!;
  serial.value = "SN1";
  serial.dispatchEvent(new Event("input"));
  await nextTick();
  button("assigned-action")!.click();
  await nextTick();
  expect(post).not.toHaveBeenCalled();
  button("assigned-confirm")!.click();
  await flush();
  expect(post).toHaveBeenCalledWith({ company_id: "A", order_id: "id", picked: [
    { sku: "RAM", location_id: "loc", reservation_id: "r1", quantity: 1, serial_numbers: ["SN1"] },
  ] });
  expect(button("assigned-action")).toBeNull();
});

it("prevents the picker from dispatching, even if the order is already staged", async () => {
  vi.spyOn(api, "assignedPickList").mockResolvedValue({ ...order, status: "picked" });
  await open(["pick_orders"]);
  expect(button("assigned-action")).toBeNull();
});

it("ignores an in-flight pick list if the grant changes during lookup", async () => {
  let resolve!: (answer: typeof order) => void;
  vi.spyOn(api, "assignedPickList").mockReturnValue(new Promise<typeof order>(done => { resolve = done; }));
  const caps = reactive(["pick_orders"]);
  await open(caps);
  caps[0] = "dispatch_orders";
  await nextTick();
  resolve(order);
  await flush();
  expect(root.textContent).not.toContain(line.name);
  expect(button("assigned-action")).toBeNull();
});

it("posts a full dispatch only once and clears stale actions on an uncertain result", async () => {
  vi.spyOn(api, "assignedPickList").mockResolvedValue({ ...order, status: "picked" });
  const post = vi.spyOn(api, "dispatchOrder").mockRejectedValue(new ApiError("network", 0, "offline"));
  await open(["dispatch_orders"]);
  button("assigned-action")!.click();
  await nextTick();
  button("assigned-confirm")!.click();
  button("assigned-confirm")!.click();
  await flush();
  expect(post).toHaveBeenCalledTimes(1);
  expect(post).toHaveBeenCalledWith({ company_id: "A", order_id: "id" });
  expect(button("assigned-confirm")).toBeNull();
  expect(root.querySelector("[role=alert]")).toBeTruthy();
});

it("grants only the selected membership capability and disables viewer controls", async () => {
  const member = { user: "employee", name: "Employee", active: true, enabled: true, role: "Warehouse Employee", can_receive: false };
  vi.spyOn(api, "members").mockResolvedValue({ members: [member, { ...member, user: "viewer", role: "Viewer" }], total: 2 });
  vi.spyOn(api, "invitations").mockResolvedValue({ invitations: [] });
  const update = vi.spyOn(api, "updateMember").mockResolvedValue({ ...member, pick_orders: true });
  app = createApp(Members, { companyId: "A", selfLogin: "owner", canManageOwners: true, canEditProfile: false });
  app.mount(root);
  await flush();
  const checks = root.querySelectorAll<HTMLInputElement>("[data-test=pick_orders]");
  expect(checks[1].disabled).toBe(true);
  expect(checks[0].disabled).toBe(false);
  checks[0].checked = true;
  checks[0].dispatchEvent(new Event("change"));
  await flush();
  expect(update).toHaveBeenCalledWith({ company_id: "A", user: "employee", pick_orders: 1 });
});
