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
const financeDraft=useDraft(props.companyId,"finance",{start,end});
const references = ref<Record<string, string>>({});
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
let active = true;
onBeforeUnmount(() => { active = false; });
const card = "panel";
const input = "field";
const button = "action";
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
  settings.value=await api.accountingSettings(props.companyId);
  saved.value=JSON.stringify(settings.value);
  batches.value = (await api.accountingBatches(props.companyId)).batches;
  loaded.value = true;
  if(props.record) requestAnimationFrame(()=>document.querySelector<HTMLElement>("main .highlighted")?.scrollIntoView({block:"center"}));
}));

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
  if(!preview.value||preview.value.issues.length){
    const info=await api.previewAccounting(request());
    for(const issue of info.issues)choices.value[issue.invoice]??={};
    preview.value=info;
    return;
  }
  const batch = await api.exportAccounting(request());
  preview.value=undefined; choices.value={};
  batches.value.unshift(batch);
});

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
  const updated = await api.decideAccounting({ company_id: props.companyId, batch_id: batch.batch_id, status, reference: references.value[batch.batch_id].trim() });
  batches.value = batches.value.map((row) => row.batch_id === updated.batch_id ? updated : row);
  delete references.value[batch.batch_id];
});
</script>

<template>
  <section class="space-y-4" data-test="finance">
    <h2 class="text-xl font-semibold">{{ t("exportSettings") }}</h2>
    <p v-if="error" :class="[card, 'border-red-600']" role="alert">{{ Object.values(error.fields||{})[0] || t("errors." + error.code) }}</p>
    <small v-if="financeDraft" role="status">{{ t(financeDraft) }}</small>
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
      <button class="action primary" :disabled="busy || dirty || !start || !end || (!!preview&&!preview.invoice_count&&!preview.credit_count)" data-test="datev-create">{{ t(preview&&!preview.issues.length?"exportBatch":"exportPreview") }}</button>
      <template v-if="preview">
        <Reconciliation class="w-full" :summary="preview"/>
        <label v-for="issue in preview.issues" :key="issue.invoice+issue.field">{{ issue.invoice }} · {{ t(issue.field==="account"?"exportAccount":"exportCenter") }}
          <select class="field" v-model="choices[issue.invoice][issue.field]" required><option v-for="v in issue.options" :key="v" :value="v">{{ v||"–" }}</option></select>
        </label>
      </template>
    </form>
    <p v-if="loaded && !batches.length">{{ t("exportEmpty") }}</p>
    <ul v-else class="space-y-3">
      <li v-for="batch in batches" :key="batch.batch_id" :class="[card, 'space-y-3',{highlighted:record===batch.batch_id}]" data-test="datev-batch">
        <strong>{{ batch.provider==="generic"?batch.file_format?.toUpperCase():"DATEV" }}</strong>
        <Reconciliation v-if="batch.summary" :summary="batch.summary"/>
        <p>{{ displayDate(batch.period_start) }} – {{ displayDate(batch.period_end) }} · <strong class="stage">{{ t(statuses[batch.status]) }}</strong> · {{ t("datevPostingCount", { count: batch.row_count }) }}</p>
        <p v-if="batch.decision_reference">{{ batch.decision_reference }}</p>
        <button v-if="batch.status !== 'voided'" type="button" :class="button" :disabled="busy" data-test="datev-download" @click="download(batch)">{{ batch.provider==="generic"?"↓ "+batch.file_format?.toUpperCase():t("datevDownload") }}</button>
        <div v-if="batch.status === 'prepared' || batch.status === 'rejected'" class="flex flex-wrap items-end gap-2">
          <label>{{ t("datevReference") }}<input v-model="references[batch.batch_id]" maxlength="250" :class="input" data-test="datev-reference"></label>
          <button type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" data-test="datev-accept" @click="decide(batch, 'accepted')">{{ t("datevAccept") }}</button>
          <button type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" @click="decide(batch, 'rejected')">{{ t("datevReject") }}</button>
          <button v-if="batch.status === 'rejected'" type="button" :class="button" :disabled="busy || !references[batch.batch_id]?.trim()" @click="decide(batch, 'voided')">{{ t("datevVoid") }}</button>
        </div>
      </li>
    </ul>
    <DailyReceipts v-if="loaded" :company-id="companyId" :key="companyId" />
  </section>
</template>
