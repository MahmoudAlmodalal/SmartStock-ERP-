<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api, type RepairReplacementCandidate, type RepairReplacementRequest } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; repairId: string; installationId: string; button: string; input: string; disabled: boolean }>();
const emit = defineEmits<{ confirm: [evidence: Pick<RepairReplacementRequest,
  "slot" | "before_check_id" | "after_check_id" | "removed_serial" | "evidence_reference">] }>();
const results = ref<RepairReplacementCandidate[] | null>(null);
const loading = ref(false);
const failed = ref(false);
let request = 0;
const selected = ref<RepairReplacementCandidate | null>(null);
const removed = ref("");
const evidence = ref("");
const checked = ref(false);
const detailsMatch = computed(() => !!selected.value
  && removed.value === selected.value.observed_before_serial && /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/.test(evidence.value));
const canConfirm = computed(() => !props.disabled && detailsMatch.value && checked.value);
watch([removed, evidence], () => { checked.value = false; }, { flush: "sync" });
watch(() => [props.companyId, props.repairId, props.installationId], close, { flush: "sync" });

function select(candidate: RepairReplacementCandidate | null) {
  selected.value = candidate;
  removed.value = evidence.value = "";
  checked.value = false;
}
function confirm() {
  const candidate = selected.value;
  if (!candidate || !canConfirm.value) return;
  emit("confirm", { slot: candidate.slot, before_check_id: candidate.before_check_id,
    after_check_id: candidate.after_check_id, removed_serial: removed.value, evidence_reference: evidence.value });
}

function close() {
  request++;
  select(null);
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
    if (data?.repair_id !== props.repairId || data.installation_id !== props.installationId || !Array.isArray(data.candidates)) {
      throw new Error("Missing or mismatched replacement candidates.");
    }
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
            <button type="button" :class="button" :disabled="disabled" class="mt-2"
              data-test="repair-replacement-select" @click="select(candidate)">{{ t("repairReplacementRecord") }}</button>
          </li>
        </ul>
        <form v-if="selected" class="space-y-2" data-test="repair-replacement-form" @submit.prevent="confirm">
          <h5 class="font-semibold">{{ t("repairReplacementRecord") }}: <bdi>{{ selected.slot }}</bdi></h5>
          <fieldset :disabled="disabled" class="space-y-2">
            <label>{{ t("repairReplacementRescan") }}
              <input v-model.trim="removed" :class="input" maxlength="80" dir="ltr" autocomplete="off" required
                data-test="repair-replacement-rescan">
            </label>
            <p v-if="removed && removed !== selected.observed_before_serial" role="status">{{ t("repairReplacementMismatch") }}</p>
            <label>{{ t("repairApprovalEvidence") }}
              <input v-model.trim="evidence" :class="input" maxlength="80" autocomplete="off" required
                data-test="repair-replacement-evidence">
            </label>
            <label class="block">
              <input v-model="checked" type="checkbox" :disabled="!detailsMatch" required data-test="repair-replacement-attest">
              {{ t("repairReplacementAttest") }}
            </label>
            <button :class="button" :disabled="!canConfirm" data-test="repair-replacement-save">{{ t("save") }}</button>
          </fieldset>
        </form>
      </template>
    </div>
  </div>
</template>
