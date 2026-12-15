<script setup lang="ts">
import { computed, inject } from "vue";
import { estimate, profitAccess, type Estimate } from "./profit";
import { t } from "./i18n";

const props = defineProps<{ input: Estimate }>();
const allowed = inject(profitAccess, undefined);
const result = computed(() => estimate(props.input));
</script>
<template>
  <p v-if="allowed && input.lines.length" class="flex flex-wrap items-center gap-2 text-sm" data-test="profit" aria-live="polite">
    {{ t("profitEstimate") }}
    <strong v-if="result"><bdi dir="ltr">{{ result.amount }} {{ input.currency }} ({{ result.percent }})</bdi></strong>
    <span v-else>{{ t("profitUnavailable") }}</span>
    <span v-if="result?.loss" class="rounded-full bg-red-100 px-3 py-1 font-semibold text-red-900 dark:bg-red-950 dark:text-red-200" data-test="below-cost">{{ t("belowCost") }}</span>
  </p>
</template>
