<script setup lang="ts">
import Reconciliation from "./Reconciliation.vue";
import DailyReceipts from "./DailyReceipts.vue";
import {computed,watch} from "vue";
import type {CommerceSettings,BatchSummary} from "./api";
import LocalDate from "./LocalDate.vue";
import { useDraft } from "./useDraft";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type DatevBatch } from "./api";
import { displayDate, t } from "./i18n";

const props = defineProps<{ record?:string; companyId: string }>();
const settings=ref<CommerceSettings>();
const setup=ref<HTMLDetailsElement>();
const saved=ref(""), message=ref(""), format=ref("csv");
const preview=ref<BatchSummary>();
const choices=ref<Record<string,Record<string,string>>>({});
const dirty=computed(()=>JSON.stringify(settings.value)!==saved.value);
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
    if (!settings.value) {
      settings.value = await api.accountingSettings(company);
      saved.value = JSON.stringify(settings.value);
    }
    const exact = exactReference.value;
    const decision = attemptedDecision;
    const rows = async (reference = "") => {
      const result = await (reference ? api.accountingBatches(company, reference) : api.accountingBatches(company));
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
  if (props.record) requestAnimationFrame(()=>document.querySelector<HTMLElement>("main .highlighted")?.scrollIntoView({block:"center"}));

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

watch([start,end,format,settings],()=>{preview.value=undefined;choices.value={};message.value=""},{deep:true,flush:"sync"});
function preset(){
  Object.assign(settings.value!,{country:"PS",provider:"generic",currencies:["ILS","USD","EUR"],sales_currency:"ILS",purchase_currency:"USD"});
  if(setup.value)setup.value.open=true;
}
function germanPreset() {
  Object.assign(settings.value!, {
    country: "DE", provider: "datev", currencies: ["EUR"],
    sales_currency: "EUR", purchase_currency: "EUR",
  });
  if (setup.value) setup.value.open = true;
}
const save=()=>run(async()=>{
  const {templates,base_currency,...body}=settings.value!;
  settings.value=await api.saveAccounting({company_id:props.companyId,...body,tax_template:body.tax_template||false});
  saved.value=JSON.stringify(settings.value);
  message.value=t("exportSaved");
});
function request(){
  return {company_id:props.companyId,period_start:start.value,period_end:end.value,provider:settings.value?.provider,
    file_format:settings.value?.provider==="datev"?"csv":format.value,resolutions:choices.value};
}
const create = () => run(async () => {
  if (exactReference.value || !start.value || !end.value) return;
  if(!preview.value||preview.value.issues.length){
    const info=await api.previewAccounting(request());
    for(const issue of info.issues)choices.value[issue.invoice]??={};
    preview.value=info;
    return;
  }
  attemptedDecision = undefined;
  const batch = await api.exportAccounting(request());
  if (!batch?.batch_id) throw new ApiError("server", 502, "Missing accounting batch confirmation.");
  if (!active) return;
  preview.value=undefined; choices.value={};
  batches.value = [batch, ...batches.value.filter(row => row.batch_id !== batch.batch_id)];
}, true);

const download = (batch: DatevBatch) => run(async () => {
  const company = props.companyId;
  const file = await api.accountingFile(company, batch.batch_id);
  if (!active || props.companyId !== company) return;
  const bytes = Uint8Array.from(atob(file.file_base64), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: file.filename.endsWith(".xlsx")?"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":batch.provider==="datev"?"text/csv;charset=windows-1252":"text/csv;charset=utf-8" }));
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
  const updated = await api.decideAccounting({ company_id: props.companyId, batch_id: batch.batch_id, status, reference });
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
    <h2 class="text-xl font-semibold">{{ t("exportSettings") }}</h2>
    <p v-if="error" :class="[card, 'border-red-600']" role="alert">{{ Object.values(error.fields||{})[0] || t("errors." + error.code) }}</p>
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
    <form v-if="settings" class="panel space-y-3" @submit.prevent="save">
      <div class="flex flex-wrap items-end gap-3">
        <label>{{ t("exportChoose") }}
          <select v-model="settings.provider" class="field" data-test="provider">
            <option value="generic">{{ t("exportGeneral") }}</option>
            <option value="datev">{{ t("exportGerman") }}</option>
            <option value="legacy">{{ t("exportLegacy") }}</option>
          </select>
        </label>
        <button v-if="settings.base_currency === 'EUR' && !settings.tax_template && (!settings.country || settings.country === 'DE')"
          type="button" class="action" data-test="export-de" @click="germanPreset">{{ t("exportDE") }}</button>
        <button type="button" class="action" @click="preset">{{ t("exportPS") }}</button>
        <span>{{ t("exportBase") }} · <strong>{{ settings.base_currency }}</strong></span>
      </div>
      <details ref="setup" :open="settings.country==='PS'&&!settings.tax_template">
        <summary>{{ t("exportSettings") }}</summary>
        <div class="mt-3 flex flex-wrap items-end gap-3">
          <label v-for="c in ['ILS','USD','EUR']" :key="c"><input type="checkbox" v-model="settings.currencies" :value="c" :disabled="settings.base_currency===c"> {{ c }}</label>
          <label>{{ t("exportSale") }}<select class="field" v-model="settings.sales_currency"><option v-for="c in settings.currencies" :key="c">{{ c }}</option></select></label>
          <label>{{ t("exportBuy") }}<select class="field" v-model="settings.purchase_currency"><option v-for="c in settings.currencies" :key="c">{{ c }}</option></select></label>
          <label>{{ t("exportCountry") }}<input class="field" v-model="settings.country" maxlength="2"></label>
          <label>{{ t("exportTaxes") }}<select class="field" v-model="settings.tax_template" :required="settings.country==='PS'"><option value="">–</option><option v-for="c in settings.templates" :key="c">{{ c }}</option></select></label>
        </div>
      </details>
      <details v-if="settings.provider==='generic'">
        <summary>{{ t("exportColumns") }}</summary>
        <label>CSV <select v-model="settings.delimiter" class="field"><option>,</option><option>;</option></select></label>
        <div v-for="(col,i) in settings.columns" :key="col.key" class="mt-2 flex flex-wrap items-center gap-2">
          <label class="w-36"><input type="checkbox" v-model="col.enabled"> <bdi>{{ col.key }}</bdi></label>
          <input class="field min-w-0 flex-1" :aria-label="col.key" v-model="col.title" required maxlength="100">
          <button type="button" class="action" :aria-label="t('exportUp')" :disabled="!i" @click="settings.columns.splice(i-1,0,...settings.columns.splice(i,1))">↑</button>
        </div>
      </details>
      <button type="submit" class="action" :disabled="busy||!dirty">{{ t("save") }}</button>
      <span role="status">{{ message }}</span>
    </form>
    <form v-if="loaded && settings && settings.provider!=='legacy'" :class="[card, 'flex flex-wrap items-end gap-3']" @submit.prevent="create">
      <label>{{ t("datevStart") }}<LocalDate v-model="start" type="date" :class="input" required data-test="datev-start" /></label>
      <label>{{ t("datevEnd") }}<LocalDate v-model="end" type="date" :min="start" :class="input" required data-test="datev-end" /></label>
      <select v-if="settings.provider==='generic'" class="field" v-model="format" aria-label="CSV / XLSX"><option value="csv">CSV</option><option value="xlsx">XLSX</option></select>
      <button class="action primary" :disabled="busy || readNeeded || !!exactReference || dirty || !start || !end || (!!preview&&!preview.invoice_count&&!preview.credit_count)" data-test="datev-create">{{ t(preview&&!preview.issues.length?"exportBatch":"exportPreview") }}</button>
      <template v-if="preview">
        <Reconciliation class="w-full" :summary="preview"/>
        <label v-for="issue in preview.issues" :key="issue.invoice+issue.field">{{ issue.invoice }} · {{ t(issue.field==="account"?"exportAccount":"exportCenter") }}
          <select class="field" v-model="choices[issue.invoice][issue.field]" required><option v-for="v in issue.options" :key="v" :value="v">{{ v||"–" }}</option></select>
        </label>
      </template>
    </form>
    <p v-if="loaded && !batches.length">{{ t("exportEmpty") }}</p>
    <ul v-else class="space-y-3">
      <li v-for="batch in batches" :key="batch.batch_id" :class="[card, 'space-y-3',{highlighted:record===batch.batch_id || exactReference===batch.batch_id}]" data-test="datev-batch">
        <strong>{{ batch.provider==="generic"?batch.file_format?.toUpperCase():"DATEV" }}</strong>
        <Reconciliation v-if="batch.summary" :summary="batch.summary"/>
        <p>{{ displayDate(batch.period_start) }} – {{ displayDate(batch.period_end) }} · <strong class="stage">{{ t(statuses[batch.status]) }}</strong> · {{ t("datevPostingCount", { count: batch.row_count }) }}</p>
        <p class="text-sm">{{ t("datevBatchId") }}: <bdi class="code break-all" data-test="datev-batch-id">{{ batch.batch_id }}</bdi></p>
        <p v-if="batch.decision_reference">{{ batch.decision_reference }}</p>
        <button v-if="batch.status !== 'voided'" type="button" :class="button" :disabled="busy || readNeeded" data-test="datev-download" @click="download(batch)">{{ batch.provider==="generic"?"↓ "+batch.file_format?.toUpperCase():t("datevDownload") }}</button>
        <div v-if="batch.status === 'prepared' || batch.status === 'rejected'" class="flex flex-wrap items-end gap-2">
          <label>{{ t("datevReference") }}<input v-model="references[batch.batch_id]" maxlength="250" :class="input" data-test="datev-reference"></label>
          <button type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-accept" @click="decide(batch, 'accepted')">{{ t("datevAccept") }}</button>
          <button type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-reject" @click="decide(batch, 'rejected')">{{ t("datevReject") }}</button>
          <button v-if="batch.status === 'rejected'" type="button" :class="button" :disabled="busy || readNeeded || !references[batch.batch_id]?.trim()" data-test="datev-void" @click="decide(batch, 'voided')">{{ t("datevVoid") }}</button>
        </div>
      </li>
    </ul>
    <DailyReceipts v-if="loaded" :company-id="companyId" :key="companyId" />
  </section>
</template>
