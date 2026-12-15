<script setup lang="ts">
import { ref } from "vue";
import { t } from "./i18n";

const props = defineProps<{ title: string; value: string; showValue?: boolean }>();
const failed = ref(false);
async function print() {
  failed.value = false;
  try {
    const { printLabel } = await import("./thermalLabel");
    printLabel(props.title, props.value);
  } catch {
    failed.value = true;
  }
}
</script>

<template>
  <button type="button" class="action text-sm" data-test="print-label" @click="print">
    {{ t("printLabel") }} <bdi v-if="showValue" dir="ltr">{{ value }}</bdi>
  </button>
  <span v-if="failed" role="alert">{{ t("labelFailed") }}</span>
</template>
