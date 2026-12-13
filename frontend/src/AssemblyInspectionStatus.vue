<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, type AssemblyInspection } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; orderId: string }>();
const inspection = ref<AssemblyInspection | null>(null);
const failed = ref(false);
const loading = ref(false);
async function load() {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    inspection.value = await api.latestAssemblyInspection(props.companyId, props.orderId);
  } catch {
    inspection.value = null;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
</script>

<template>
  <section class="mt-3 space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
    data-test="assembly-inspection-status" :aria-busy="loading">
    <h3 class="font-semibold">{{ t("buildInspectionTitle") }}</h3>
    <p v-if="failed" role="alert">{{ t("buildInspectionReadError") }}</p>
    <template v-else-if="inspection">
      <p v-if="inspection.work_order"><bdi class="code">{{ inspection.work_order }}</bdi></p>
      <p v-if="!inspection.latest" role="status">{{ t("buildInspectionAbsent") }}</p>
      <template v-else>
        <p role="status">{{ t(inspection.latest.passed ? "buildInspectionPassed" : "buildInspectionFailed") }}</p>
        <p>{{ t("buildInspectionScannedLabel") }} <bdi class="code">{{ inspection.latest.device_serial }}</bdi></p>
        <p class="break-all"><bdi class="code">{{ inspection.latest.inspection_id }}</bdi></p>
        <ul class="space-y-1" data-test="assembly-inspection-checks">
          <li v-for="row in inspection.latest.checks" :key="row.check">
            {{ t("buildInspectionCheck." + row.check) }} · {{ t(row.result === "pass" ? "buildInspectionCheckPass" : "buildInspectionCheckFail") }}
            · <bdi class="code">{{ row.evidence_reference }}</bdi>
          </li>
        </ul>
      </template>
    </template>
    <button type="button" class="min-h-11 rounded border border-slate-500 px-3" :disabled="loading"
      data-test="assembly-inspection-refresh" @click="load">{{ t("buildInspectionRefresh") }}</button>
  </section>
</template>
