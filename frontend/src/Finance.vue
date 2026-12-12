<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type DatevBatch } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const batches = ref<DatevBatch[]>([]);
const start = ref("");
const end = ref("");
const references = ref<Record<string, string>>({});
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
let active = true;
onBeforeUnmount(() => { active = false; });
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";
const input = "mt-1 block w-full min-h-11 rounded border border-slate-500 bg-white px-3 dark:bg-slate-900";
const button = "min-h-11 rounded border border-slate-500 px-3 font-medium disabled:opacity-50";
const statuses = { prepared: "datevPrepared", accepted: "datevAccepted", rejected: "datevRejected", voided: "datevVoided" } as const;

async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (failure) {
    error.value = failure as ApiError;
  } finally {
    busy.value = false;
  }
}

onMounted(() => run(async () => {
  batches.value = (await api.datevBatches(props.companyId)).batches;
  loaded.value = true;
}));

const create = () => run(async () => {
  const batch = await api.createDatevBatch({ company_id: props.companyId, period_start: start.value, period_end: end.value });
  batches.value.unshift(batch);
});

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
  const updated = await api.decideDatevBatch({ company_id: props.companyId, batch_id: batch.batch_id, status, reference: references.value[batch.batch_id].trim() });
  batches.value = batches.value.map((row) => row.batch_id === updated.batch_id ? updated : row);
  delete references.value[batch.batch_id];
});
</script>

<template>
  <section class="space-y-4" data-test="finance">
    <h2 class="text-xl font-semibold">{{ t("datevTitle") }}</h2>
    <p v-if="error" :class="[card, 'border-red-600']" role="alert">{{ t("errors." + error.code) }}</p>
    <form v-if="loaded" :class="[card, 'flex flex-wrap items-end gap-3']" @submit.prevent="create">
      <label>{{ t("datevStart") }}<input v-model="start" type="date" :class="input" required data-test="datev-start"></label>
      <label>{{ t("datevEnd") }}<input v-model="end" type="date" :min="start" :class="input" required data-test="datev-end"></label>
      <button :class="button" :disabled="busy || !start || !end" data-test="datev-create">{{ t("datevCreate") }}</button>
    </form>
    <p v-if="loaded && !batches.length">{{ t("datevNoBatches") }}</p>
    <ul v-else class="space-y-3">
      <li v-for="batch in batches" :key="batch.batch_id" :class="[card, 'space-y-3']" data-test="datev-batch">
        <p>{{ batch.period_start }} – {{ batch.period_end }} · {{ t(statuses[batch.status]) }} · {{ t("datevPostingCount", { count: batch.row_count }) }}</p>
        <p v-if="batch.decision_reference">{{ batch.decision_reference }}</p>
        <button v-if="batch.status !== 'voided'" type="button" :class="button" :disabled="busy" data-test="datev-download" @click="download(batch)">{{ t("datevDownload") }}</button>
        <div v-if="batch.status === 'prepared' || batch.status === 'rejected'" class="flex flex-wrap items-end gap-2">
          <label>{{ t("datevReference") }}<input v-model="references[batch.batch_id]" maxlength="250" :class="input" data-test="datev-reference"></label>
          <button type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" data-test="datev-accept" @click="decide(batch, 'accepted')">{{ t("datevAccept") }}</button>
          <button type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" @click="decide(batch, 'rejected')">{{ t("datevReject") }}</button>
          <button v-if="batch.status === 'rejected'" type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" @click="decide(batch, 'voided')">{{ t("datevVoid") }}</button>
        </div>
      </li>
    </ul>
  </section>
</template>
