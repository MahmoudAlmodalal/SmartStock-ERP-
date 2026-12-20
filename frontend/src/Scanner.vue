<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ScanLine } from "@lucide/vue";
import { t } from "./i18n";

const emit = defineEmits<{ scan: [value: string, stillActive?: () => boolean] }>();
const code = ref("");
const video = ref<HTMLVideoElement>();
const failed = ref(false);
const camera = ref(false);
let stream: MediaStream | undefined;
let stopWatchingCamera: (() => void) | undefined;
let frame = 0;
let epoch = 0;
type Reader = new () => { detect: (source: HTMLVideoElement) => Promise<{rawValue:string}[]> };
const Detector = (window as Window & {BarcodeDetector?: Reader}).BarcodeDetector;
const cameraAvailable = !!Detector && typeof navigator.mediaDevices?.getUserMedia === "function";
function submit() {
  if (code.value.trim()) emit("scan",code.value.trim());
  code.value = "";
}
function stop() {
  epoch++;
  cancelAnimationFrame(frame);
  stopWatchingCamera?.();
  stopWatchingCamera = undefined;
  stream?.getTracks().forEach(track => track.stop());
  stream = undefined;
  if (video.value) video.value.srcObject = null;
  camera.value = false;
}
async function start() {
  if (!cameraAvailable || !Detector || document.hidden) return;
  const token = ++epoch;
  camera.value = true;
  failed.value = false;
  try {
    const device = await navigator.mediaDevices.getUserMedia({ video:{facingMode:"environment"} });
    if (token !== epoch) { device.getTracks().forEach(track => track.stop()); return; }
    if (document.hidden) { device.getTracks().forEach(track => track.stop()); stop(); return; }
    stream = device;
    const tracks = device.getTracks();
    const onCameraEnded = () => {
      if (token !== epoch) return;
      stop();
      failed.value = true;
    };
    for (const track of tracks) track.addEventListener("ended", onCameraEnded);
    stopWatchingCamera = () => {
      for (const track of tracks) track.removeEventListener("ended", onCameraEnded);
    };
    // The device can be disconnected or its permission withdrawn while opening.
    if (tracks.length === 0 || tracks.some(track => track.readyState === "ended")) {
      onCameraEnded();
      return;
    }
    video.value!.srcObject = device;
    await video.value!.play();
    if (token !== epoch) return;
    const detector = new Detector();
    let last = "";
    let seen = 0;
    async function read() {
      if (token !== epoch) return;
      try {
        const [hit] = await detector.detect(video.value!);
        if (token !== epoch) return;
        if (hit) {
          if (hit.rawValue !== last) emit("scan", hit.rawValue, () => token === epoch && !document.hidden);
          last = hit.rawValue;
          seen = performance.now();
        } else if (performance.now()-seen > 900) last = "";
        if (token === epoch) frame = requestAnimationFrame(read);
      } catch { if (token === epoch) { stop(); failed.value = true; } }
    }
    read();
  } catch { if (token === epoch) { stop(); failed.value = true; } }
}
function onVisibilityChange() {
  // A camera grant is only for active scanning; returning never restarts it.
  if (document.hidden) stop();
}
onMounted(() => {
  document.addEventListener("visibilitychange", onVisibilityChange);
  window.addEventListener("pagehide", stop);
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", onVisibilityChange);
  window.removeEventListener("pagehide", stop);
  stop();
});
</script>
<template>
  <form class="flex flex-wrap gap-2 items-end" @submit.prevent="submit">
    <label class="grow">{{ t("scanCode") }}<input class="field" v-model="code" data-test="scan" autocomplete="off" /></label>
    <button class="action" :aria-label="t('scanCode')"><ScanLine :size="20"/></button>
    <button v-if="cameraAvailable" type="button" class="action" data-test="scanner-camera"
            @click="camera ? stop() : start()">{{ t(camera?'stopCamera':'startCamera') }}</button>
    <video ref="video" playsinline muted v-show="camera" class="w-full max-h-48"/>
    <p v-if="failed" role="alert">{{ t("retryScan") }}</p>
  </form>
</template>
