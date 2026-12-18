<script setup lang="ts">
import { computed } from "vue";
import { t } from "./i18n";
const text = defineModel<string>({ default: "" });
defineProps<{ quantity: number; invalid?: boolean; test?: string; disabled?: boolean }>();
const scans = computed(() => text.value.split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean));
const duplicates = computed(() => {
  const seen = new Set<string>();
  return [...new Set(scans.value.filter(s => {
    const key = s.toLowerCase();
    if (seen.has(key)) return true;
    seen.add(key);
    return false;
  }))];
});
</script>
<template>
  <label class="block">
    {{ t("receiptSerials") }} · <bdi>{{ scans.length }} / {{ quantity }}</bdi>
    <textarea v-model="text" dir="ltr" rows="3" class="block w-full rounded border p-2 font-mono dark:bg-slate-800"
      :aria-invalid="invalid || !!duplicates.length" :disabled="disabled" :data-test="test ?? 'receipt-serials'"></textarea>
    <span v-if="duplicates.length" role="alert" class="text-red-700 dark:text-red-300">{{ t("pcDuplicates") }} · <bdi>{{ duplicates.join(", ") }}</bdi></span>
    <span v-else-if="invalid" role="alert" class="text-red-700 dark:text-red-300">{{ t("receiptSerialError") }}</span>
  </label>
</template>
