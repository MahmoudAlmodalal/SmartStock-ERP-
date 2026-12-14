<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { ScanLine } from "@lucide/vue";
import { t } from "./i18n";

const emit = defineEmits<{ scan: [value: string] }>();
const code = ref("");
const video = ref<HTMLVideoElement>();
const failed = ref(false);
const camera = ref(false);
let stream: MediaStream | undefined;
let frame = 0;
let epoch = 0;
type Reader = new () => { detect: (source: HTMLVideoElement) => Promise<{rawValue:string}[]> };
const Detector = (window as Window & {BarcodeDetector?: Reader}).BarcodeDetector;
function submit() {
  if (code.value.trim()) emit("scan",code.value.trim());
  code.value = "";
}
function stop() {
  epoch++;
  cancelAnimationFrame(frame);
  stream?.getTracks().forEach(track => track.stop());
  camera.value = false;
}
async function start() {
  if (!Detector) return;
  const token = ++epoch;
  camera.value = true;
  failed.value = false;
  try {
    const device = await navigator.mediaDevices.getUserMedia({ video:{facingMode:"environment"} });
    if (token !== epoch) { device.getTracks().forEach(track => track.stop()); return; }
    stream = device;
    video.value!.srcObject = device;
    await video.value!.play();
    const detector = new Detector();
    let last = "";
    let seen = 0;
    async function read() {
      if (token !== epoch) return;
      try {
        const [hit] = await detector.detect(video.value!);
        if (token !== epoch) return;
        if (hit) {
          if (hit.rawValue !== last) emit("scan",hit.rawValue);
          last = hit.rawValue;
          seen = performance.now();
        } else if (performance.now()-seen > 900) last = "";
        frame = requestAnimationFrame(read);
      } catch { if (token === epoch) { stop(); failed.value = true; } }
    }
    read();
  } catch { if (token === epoch) { stop(); failed.value = true; } }
}
onBeforeUnmount(stop);
</script>
<template>
  <form class="flex flex-wrap gap-2 items-end" @submit.prevent="submit">
    <label class="grow">{{ t("scanCode") }}<input class="field" v-model="code" data-test="scan" autocomplete="off" /></label>
    <button class="action" :aria-label="t('scanCode')"><ScanLine :size="20"/></button>
    <button v-if="Detector" type="button" class="action" @click="camera ? stop() : start()">{{ t(camera?'stopCamera':'startCamera') }}</button>
    <video ref="video" playsinline muted v-show="camera" class="w-full max-h-48"/>
    <p v-if="failed" role="alert">{{ t("retryScan") }}</p>
  </form>
</template>
