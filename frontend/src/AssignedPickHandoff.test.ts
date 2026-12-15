import { createApp, h, nextTick, ref, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import AssignedPickHandoff from "./AssignedPickHandoff.vue";
import { api, ApiError } from "./api";

const fixture = { reference: "F3NW-T76A-JK2M-Q", expires_in: 900 };
const scope = ref({ companyId: "fixture-a", orderId: "first", login: "supervisor", blocked: false });
let app: App | undefined;
let host: HTMLElement;
const button = () => host.querySelector<HTMLButtonElement>('[data-test="assigned-pick-issue"]')!;
const code = () => host.querySelector('[data-test="assigned-pick-issued-code"]');
const feedback = () => host.querySelector('[data-test="assigned-pick-handoff-feedback"]');

function mount(onSessionChanged = vi.fn()) {
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(AssignedPickHandoff, { ...scope.value, onSessionChanged }) });
  app.mount(host);
}

async function settle() {
  for (let i = 0; i < 4; i++) await nextTick();
}

afterEach(() => {
  app?.unmount();
  host?.remove();
  scope.value = { companyId: "fixture-a", orderId: "first", login: "supervisor", blocked: false };
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("issues only once, displays an opaque code and removes it by its deadline", async () => {
  vi.useFakeTimers();
  const issue = vi.spyOn(api, "issueAssignedPickReference").mockResolvedValue(fixture);
  mount();
  button().click();
  button().click();
  await settle();
  expect(issue).toHaveBeenCalledExactlyOnceWith("fixture-a", "first");
  expect(code()?.textContent).toBe(fixture.reference);
  expect(button().disabled).toBe(true);
  vi.advanceTimersByTime(900 * 1000);
  await settle();
  expect(code()).toBeNull();
  expect(feedback()).not.toBeNull();
  expect(button().disabled).toBe(false);
});

it("ignores a delayed code after an order changes and clears a visible code on session change", async () => {
  let finish!: (code: typeof fixture) => void;
  vi.spyOn(api, "issueAssignedPickReference")
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce({ ...fixture, reference: "R3NW-T76A-JK2M-Q" });
  mount();
  button().click();
  scope.value = { ...scope.value, orderId: "second" };
  await settle();
  button().click();
  await settle();
  finish(fixture);
  await settle();
  expect(code()?.textContent).toBe("R3NW-T76A-JK2M-Q");
  scope.value = { ...scope.value, login: "another-supervisor" };
  await settle();
  expect(code()).toBeNull();
});

it("does not issue while blocked and notifies the parent when a session expires", async () => {
  const auth = new ApiError("authentication_required", 401, "Not signed in.");
  const issue = vi.spyOn(api, "issueAssignedPickReference").mockRejectedValue(auth);
  const expired = vi.fn();
  scope.value = { ...scope.value, blocked: true };
  mount(expired);
  button().click();
  await settle();
  expect(issue).not.toHaveBeenCalled();
  scope.value = { ...scope.value, blocked: false };
  await settle();
  button().click();
  await settle();
  expect(expired).toHaveBeenCalledWith(auth);
  expect(code()).toBeNull();
});
