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

function cameraTrack(readyState: MediaStreamTrackState = "live") {
  return Object.assign(new EventTarget(), { readyState, stop: vi.fn() });
}

function cameraStream(track: ReturnType<typeof cameraTrack>) {
  return { getTracks: () => [track] } as unknown as MediaStream;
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
  const track = cameraTrack();
  const start = vi.fn().mockResolvedValue(cameraStream(track));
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
  expect(track.stop).toHaveBeenCalledOnce();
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
  const track = cameraTrack();
  const detect = vi.fn();
  camera(vi.fn().mockReturnValue(new Promise(resolve => { grant = resolve; })), detect);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  mount();
  button()!.click();
  window.dispatchEvent(new Event("pagehide"));
  grant(cameraStream(track));
  await settle();
  expect(track.stop).toHaveBeenCalledOnce();
  expect(detect).not.toHaveBeenCalled();
  expect(host.querySelector("video")?.srcObject).toBeNull();
});

it("ignores a pending barcode after the camera ends and lets the operator restart or type", async () => {
  let result!: (hits: { rawValue: string }[]) => void;
  const detect = vi.fn()
    .mockReturnValueOnce(new Promise(resolve => { result = resolve; }))
    .mockReturnValue(new Promise(() => {}));
  const first = cameraTrack();
  const second = cameraTrack();
  const start = vi.fn()
    .mockResolvedValueOnce(cameraStream(first))
    .mockResolvedValueOnce(cameraStream(second));
  camera(start, detect);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const scan = mount();
  button()!.click();
  await settle();
  expect(detect).toHaveBeenCalledOnce();
  first.readyState = "ended";
  first.dispatchEvent(new Event("ended"));
  await settle();
  expect(first.stop).toHaveBeenCalledOnce();
  expect(host.querySelector("video")?.srcObject).toBeNull();
  expect(host.querySelector('[role="alert"]')).not.toBeNull();
  result([{ rawValue: "STALE-STOCK" }]);
  await settle();
  expect(scan).not.toHaveBeenCalled();

  typeAndSubmit("FIXTURE-TYPED");
  expect(scan).toHaveBeenCalledExactlyOnceWith("FIXTURE-TYPED");
  button()!.click();
  await settle();
  expect(start).toHaveBeenCalledTimes(2);
  expect(detect).toHaveBeenCalledTimes(2);
  expect(host.querySelector('[role="alert"]')).toBeNull();
  first.dispatchEvent(new Event("ended"));
  expect(second.stop).not.toHaveBeenCalled();
});

it("does not scan a camera stream that has already ended before setup", async () => {
  const track = cameraTrack("ended");
  const detect = vi.fn();
  camera(vi.fn().mockResolvedValue(cameraStream(track)), detect);
  vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  mount();
  button()!.click();
  await settle();
  expect(detect).not.toHaveBeenCalled();
  expect(track.stop).toHaveBeenCalledOnce();
  expect(host.querySelector('[role="alert"]')).not.toBeNull();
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
