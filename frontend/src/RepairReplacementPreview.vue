<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { api, type RepairReplacementCandidate } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; repairId: string; installationId: string; button: string }>();
const results = ref<RepairReplacementCandidate[] | null>(null);
const loading = ref(false);
const failed = ref(false);
let request = 0;

function close() {
  request++;
  results.value = null;
  loading.value = false;
  failed.value = false;
}
onBeforeUnmount(close);

async function open() {
  const current = ++request;
  loading.value = true;
  failed.value = false;
  try {
    const data = await api.repairReplacementCandidates(props.companyId, props.repairId, props.installationId);
    if (current !== request) return;
    if (!Array.isArray(data?.candidates)) throw new Error("Missing replacement candidates.");
    results.value = data.candidates;
  } catch {
    if (current === request) failed.value = true;
  } finally {
    if (current === request) loading.value = false;
  }
}
</script>

<template>
  <div class="mt-2 space-y-2" data-test="repair-replacement-preview">
    <button v-if="results === null && !loading" type="button" :class="button"
      data-test="repair-replacement-preview-open" @click="open">{{ t("repairReplacementPreviewOpen") }}</button>
    <button v-else type="button" :class="button"
      data-test="repair-replacement-preview-close" @click="close">{{ t("repairReplacementPreviewClose") }}</button>
    <p v-if="loading" role="status">{{ t("loading") }}</p>
    <p v-if="failed" role="alert">{{ t("repairReplacementPreviewError") }}</p>
    <div v-if="results !== null" class="space-y-2" data-test="repair-replacement-preview-result">
      <p v-if="!results.length" role="status">{{ t("repairReplacementPreviewEmpty") }}</p>
      <template v-else>
        <p>{{ t("repairReplacementPreviewNote") }}</p>
        <ul class="space-y-2">
          <li v-for="candidate in results" :key="candidate.slot" class="rounded border border-slate-300 p-2 dark:border-slate-600">
            <h5 class="font-medium"><bdi>{{ candidate.slot }}</bdi></h5>
            <dl class="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
              <dt>{{ t("repairReplacementObservedBefore") }}</dt><dd><bdi class="code break-all">{{ candidate.observed_before_serial }}</bdi></dd>
              <dt>{{ t("repairReplacementInstalled") }}</dt><dd><bdi class="code break-all">{{ candidate.installed_serial }}</bdi></dd>
              <dt>{{ t("repairReplacementBefore") }}</dt><dd><bdi class="code break-all">{{ candidate.before_check_id }}</bdi></dd>
              <dt>{{ t("repairReplacementAfter") }}</dt><dd><bdi class="code break-all">{{ candidate.after_check_id }}</bdi></dd>
            </dl>
          </li>
        </ul>
      </template>
    </div>
  </div>
</template>
