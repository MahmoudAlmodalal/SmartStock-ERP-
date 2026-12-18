import { createApp, h, nextTick, type App } from "vue";
import { afterEach, expect, it, vi } from "vitest";
import Scanner from "./Scanner.vue";

let app: App | undefined;
let host: HTMLElement;
const originalMedia = Object.getOwnPropertyDescriptor(navigator, "mediaDevices");

function camera(getUserMedia: MediaDevices["getUserMedia"], detect = vi.fn().mockResolvedValue([])) {
  vi.stubGlobal("BarcodeDetector", class { detect = detect });
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
}

function mount() {
  const scan = vi.fn();
  host = document.createElement("div");
  document.body.append(host);
  app = createApp({ render: () => h(Scanner, { onScan: scan }) });
  app.mount(host);
  return scan;
}

const button = () => host.querySelector<HTMLButtonElement>('[data-test="scanner-camera"]');
function typeAndSubmit(code: string) {
  const field = host.querySelector<HTMLInputElement>('[data-test="scan"]')!;
  field.value = code;
  field.dispatchEvent(new Event("input"));
  field.form!.dispatchEvent(new Event("submit", { cancelable: true }));
}
async function settle() {
  for (let i = 0; i < 4; i++) await nextTick();
}

afterEach(() => {
  app?.unmount();
  host?.remove();
  if (originalMedia) Object.defineProperty(navigator, "mediaDevices", originalMedia);
  else Reflect.deleteProperty(navigator, "mediaDevices");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("releases the camera in the background and ignores a scan that arrives after suspension", async () => {
  let done!: (hits: { rawValue: string }[]) => void;
  const detect = vi.fn().mockReturnValue(new Promise(resolve => { done = resolve; }));
  const stop = vi.fn();
  const start = vi.fn().mockResolvedValue({ getTracks: () => [{ stop }] });
  camera(start, detect);
  let hidden = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  const scan = mount();
  button()!.click();
  await settle();
  expect(detect).toHaveBeenCalledOnce();
  hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(stop).toHaveBeenCalledOnce();
  expect(host.querySelector("video")?.srcObject).toBeNull();
  done([{ rawValue: "STALE-SCAN" }]);
  hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(scan).not.toHaveBeenCalled();
  expect(start).toHaveBeenCalledOnce();
  typeAndSubmit("FIXTURE-STOCK");
  expect(scan).toHaveBeenCalledExactlyOnceWith("FIXTURE-STOCK");
});

it("stops a late camera-permission grant after leaving the page", async () => {
  let grant!: (stream: MediaStream) => void;
  const stop = vi.fn();
  const detect = vi.fn();
  camera(vi.fn().mockReturnValue(new Promise(resolve => { grant = resolve; })), detect);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  mount();
  button()!.click();
  window.dispatchEvent(new Event("pagehide"));
  grant({ getTracks: () => [{ stop }] } as unknown as MediaStream);
  await settle();
  expect(stop).toHaveBeenCalledOnce();
  expect(detect).not.toHaveBeenCalled();
  expect(host.querySelector("video")?.srcObject).toBeNull();
});

it("keeps manual input when the browser cannot open a camera", () => {
  vi.stubGlobal("BarcodeDetector", class {});
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
  const scan = mount();
  expect(button()).toBeNull();
  typeAndSubmit("FIXTURE-MANUAL");
  expect(scan).toHaveBeenCalledExactlyOnceWith("FIXTURE-MANUAL");
});
