<script setup lang="ts">
import { useDraft } from "./useDraft";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type DatevBatch } from "./api";
import { t } from "./i18n";

const props = defineProps<{ record?:string; companyId: string }>();
const batches = ref<DatevBatch[]>([]);
const start = ref("");
const end = ref("");
const { status: financeDraft, canRetryRead, retryRead }=useDraft(props.companyId,"finance",{start,end});
const references = ref<Record<string, string>>({});
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
const batchReference = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const lookupText = ref(props.record?.trim().toLowerCase() ?? "");
const exactReference = ref(batchReference.test(lookupText.value) ? lookupText.value : "");
const readNeeded = ref(true);
const outcomeUnclear = ref(false);
let attemptedDecision: { batch: string; status: DatevBatch["status"]; reference: string } | undefined;
let active = true;
onBeforeUnmount(() => { active = false; });
const card = "panel";
const input = "field";
const button = "action";
const statuses = { prepared: "datevPrepared", accepted: "datevAccepted", rejected: "datevRejected", voided: "datevVoided" } as const;

async function run(action: () => Promise<void>, write = false) {
  if (busy.value || !active || (write && readNeeded.value)) return;
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (failure) {
    error.value = failure instanceof ApiError ? failure : new ApiError("unknown", 0, "Could not complete the DATEV request.");
    if (write && (!(failure instanceof ApiError) || failure.uncertain || failure.code === "idempotency_conflict")) {
      readNeeded.value = true;
      outcomeUnclear.value = true;
    }
  } finally {
    busy.value = false;
  }
}

function readBatches() {
  return run(async () => {
    const company = props.companyId;
    const exact = exactReference.value;
    const decision = attemptedDecision;
    const rows = async (reference = "") => {
      const result = await (reference ? api.datevBatches(company, reference) : api.datevBatches(company));
      if (!Array.isArray(result?.batches) || (reference && (result.batches.length !== 1
        || result.batches[0].batch_id !== reference))) {
        throw new ApiError("server", 502, "Missing or mismatched DATEV batch evidence.");
      }
      return result.batches;
    };
    const listed = await rows(exact);
    if (!active || props.companyId !== company) return;
    if (!exact && decision && !listed.some(row => row.batch_id === decision.batch)) {
      listed.unshift(...await rows(decision.batch));
    }
    if (!active || props.companyId !== company) return;
    batches.value = listed;
    if (attemptedDecision && listed.some(row => row.batch_id === attemptedDecision?.batch
      && row.status === attemptedDecision.status && row.decision_reference === attemptedDecision.reference)) {
      delete references.value[attemptedDecision.batch];
    }
    attemptedDecision = undefined;
    loaded.value = true;
    readNeeded.value = outcomeUnclear.value = false;

  });
}
onMounted(readBatches);

function changeQuery(recent: boolean) {
  if (busy.value || outcomeUnclear.value) return;
  const next = recent ? "" : lookupText.value.trim().toLowerCase();
  if (!recent && !batchReference.test(next)) return;
  exactReference.value = lookupText.value = next;
  readNeeded.value = true;
  loaded.value = false;
  batches.value = [];
  void readBatches();
}

const create = () => run(async () => {
  if (exactReference.value || !start.value || !end.value) return;
  attemptedDecision = undefined;
  const batch = await api.createDatevBatch({ company_id: props.companyId, period_start: start.value, period_end: end.value });
  if (!batch?.batch_id) throw new ApiError("server", 502, "Missing DATEV batch confirmation.");
  if (!active) return;
  batches.value = [batch, ...batches.value.filter(row => row.batch_id !== batch.batch_id)];
}, true);

const download = (batch: DatevBatch) => run(async () => {
  const company = props.companyId;
  const file = await api.downloadDatevBatch(company, batch.batch_id);
  if (!active || props.companyId !== company) return;
  const bytes = Uint8Array.from(atob(file.file_base64), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "text/csv;charset=windows-1252" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = file.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

const decide = (batch: DatevBatch, status: "accepted" | "rejected" | "voided") => run(async () => {
  const reference = references.value[batch.batch_id]?.trim();
  if (!reference) return;
  attemptedDecision = { batch: batch.batch_id, status, reference };
  const updated = await api.decideDatevBatch({ company_id: props.companyId, batch_id: batch.batch_id, status, reference });
  if (updated?.batch_id !== batch.batch_id || updated.status !== status || updated.decision_reference !== reference) {
    throw new ApiError("server", 502, "Missing DATEV decision confirmation.");
  }
  if (!active) return;
  batches.value = batches.value.map((row) => row.batch_id === updated.batch_id ? updated : row);
  delete references.value[batch.batch_id];
  attemptedDecision = undefined;
}, true);
</script>

<template>
  <section class="space-y-4" data-test="finance">
    <h2 class="text-xl font-semibold">{{ t("datevTitle") }}</h2>
    <p v-if="error" :class="[card, 'border-red-600']" role="alert">{{ t("errors." + error.code) }}</p>
    <p v-if="outcomeUnclear" role="status" data-test="datev-outcome-unclear">{{ t("datevOutcomeUnclear") }}</p>
    <button v-if="readNeeded && (!busy || outcomeUnclear)" type="button" :class="button" :disabled="busy"
      data-test="datev-reload" @click="readBatches">{{ t("datevReadStatus") }}</button>
    <form :class="[card, 'flex flex-wrap items-end gap-3']" @submit.prevent="changeQuery(false)">
      <label>{{ t("datevBatchId") }}<input v-model="lookupText" type="search" maxlength="80" dir="ltr" autocomplete="off"
        :class="input" :disabled="busy || outcomeUnclear" data-test="datev-batch-search"></label>
      <button :class="button" type="submit" :disabled="busy || outcomeUnclear || !batchReference.test(lookupText.trim().toLowerCase())"
        data-test="datev-batch-find">{{ t("datevFindBatch") }}</button>
      <button v-if="exactReference" :class="button" type="button" :disabled="busy || outcomeUnclear"
        data-test="datev-batch-recent" @click="changeQuery(true)">{{ t("datevRecentBatches") }}</button>
    </form>
    <small v-if="financeDraft" role="status">{{ t(financeDraft) }}</small>
    <button v-if="canRetryRead" type="button" :class="button" data-test="finance-draft-retry" @click="retryRead">{{ t("draftReloadSaved") }}</button>
    <form v-if="loaded && !exactReference" :class="[card, 'flex flex-wrap items-end gap-3']" @submit.prevent="create">
      <label>{{ t("datevStart") }}<input v-model="start" type="date" :class="input" required data-test="datev-start"></label>
      <label>{{ t("datevEnd") }}<input v-model="end" type="date" :min="start" :class="input" required data-test="datev-end"></label>
      <button class="action primary" :disabled="busy || readNeeded || !start || !end" data-test="datev-create">{{ t("datevCreate") }}</button>
    </form>
    <p v-if="loaded && !batches.length">{{ t("datevNoBatches") }}</p>
    <ul v-else class="space-y-3">
      <li v-for="batch in batches" :key="batch.batch_id" :class="[card, 'space-y-3',{highlighted:exactReference===batch.batch_id}]" data-test="datev-batch">
        <p>{{ batch.period_start }} – {{ batch.period_end }} · <strong class="stage">{{ t(statuses[batch.status]) }}</strong> · {{ t("datevPostingCount", { count: batch.row_count }) }}</p>
        <p class="text-sm">{{ t("datevBatchId") }}: <bdi class="code break-all" data-test="datev-batch-id">{{ batch.batch_id }}</bdi></p>
        <p v-if="batch.decision_reference">{{ batch.decision_reference }}</p>
        <button v-if="batch.status !== 'voided'" type="button" :class="button" :disabled="busy || readNeeded" data-test="datev-download" @click="download(batch)">{{ t("datevDownload") }}</button>
        <div v-if="batch.status === 'prepared' || batch.status === 'rejected'" class="flex flex-wrap items-end gap-2">
          <label>{{ t("datevReference") }}<input v-model="references[batch.batch_id]" maxlength="250" :class="input" data-test="datev-reference"></label>
          <button type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-accept" @click="decide(batch, 'accepted')">{{ t("datevAccept") }}</button>
          <button type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-reject" @click="decide(batch, 'rejected')">{{ t("datevReject") }}</button>
          <button v-if="batch.status === 'rejected'" type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-void" @click="decide(batch, 'voided')">{{ t("datevVoid") }}</button>
        </div>
      </li>
    </ul>
  </section>
</template>
