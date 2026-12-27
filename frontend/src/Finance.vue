<script setup lang="ts">
import Reconciliation from "./Reconciliation.vue";
import DailyReceipts from "./DailyReceipts.vue";
import { computed, watch } from "vue";
import type {CommerceSettings,BatchSummary} from "./api";
import LocalDate from "./LocalDate.vue";
import { useDraft } from "./useDraft";
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type DatevBatch, type OrderProfitabilityRehearsal, type ReceivablesRehearsal, type SalesCustomer } from "./api";
import { displayDate, t } from "./i18n";
import SupplierPayablesRehearsal from "./SupplierPayablesRehearsal.vue";

const props = defineProps<{ record?:string; companyId: string; receivablesRehearsal?: boolean; payablesRehearsal?: boolean; profitabilityOrder?: string }>();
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
const profitSnapshot = ref<OrderProfitabilityRehearsal>();
const profitLoading = ref(false);
const profitError = ref<"loadFailed" | "profitabilityRehearsal.unavailable">();
const profitDenied = ref(false);
const profitCleared = ref(false);
let profitRevision = 0;
const profitMetrics = ["net_revenue", "net_cogs", "gross_profit", "gross_profit_pct", "net_carrier_cost",
  "contribution_after_freight", "contribution_pct"] as const;

watch(() => [props.companyId, props.profitabilityOrder], () => {
  ++profitRevision;
  profitSnapshot.value = undefined;
  profitLoading.value = false;
  profitError.value = undefined;
  profitDenied.value = false;
  profitCleared.value = false;
}, { flush: "sync" });

function discardProfitability() {
  if (!profitSnapshot.value && !profitLoading.value) return;
  ++profitRevision;
  profitSnapshot.value = undefined;
  profitLoading.value = false;
  profitCleared.value = true;
}

function clearHiddenProfitability() {
  if (document.visibilityState === "hidden") discardProfitability();
}

onMounted(() => {
  document.addEventListener("visibilitychange", clearHiddenProfitability);
  window.addEventListener("pagehide", discardProfitability);
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", clearHiddenProfitability);
  window.removeEventListener("pagehide", discardProfitability);
});

const decimalText = /^-?\d+(?:\.\d+)?$/;
const profitSources = ["revenue", "cost", "carrier"] as const;

function isProfitabilitySnapshot(value: unknown, company: string, order: string): value is OrderProfitabilityRehearsal {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const snapshot = value as Record<string, unknown>;
  if (snapshot.company_id !== company || snapshot.order_id !== order || snapshot.rehearsal_only !== true ||
      typeof snapshot.currency !== "string" || snapshot.currency.length !== 3 || !/^[A-Z]{3}$/.test(snapshot.currency)) return false;
  if (!profitMetrics.every(metric => {
    const amount = snapshot[metric];
    return amount === null || (typeof amount === "string" && amount.length <= 96 && amount.trim() === amount && decimalText.test(amount));
  })) return false;

  const missing = snapshot.missing_sources;
  if (!Array.isArray(missing) || new Set(missing).size !== missing.length ||
      !missing.every(source => profitSources.some(known => known === source))) return false;
  for (const [source, metric] of [["revenue", "net_revenue"], ["cost", "net_cogs"], ["carrier", "net_carrier_cost"]] as const) {
    if (missing.includes(source) !== (snapshot[metric] === null)) return false;
  }
  // Percentages can be null even when inputs are verified (for example, zero revenue).
  const grossInputsMissing = missing.includes("revenue") || missing.includes("cost");
  if ((snapshot.gross_profit === null) !== grossInputsMissing) return false;
  if ((snapshot.contribution_after_freight === null) !== (missing.length > 0)) return false;
  if (snapshot.gross_profit_pct !== null && snapshot.gross_profit === null) return false;
  return snapshot.contribution_pct === null || snapshot.contribution_after_freight !== null;
}

async function loadProfitability() {
  const company = props.companyId, order = props.profitabilityOrder;
  if (!active || !order || profitLoading.value || profitDenied.value || document.visibilityState === "hidden") return;
  const revision = ++profitRevision;
  const current = () => active && revision === profitRevision && props.companyId === company && props.profitabilityOrder === order;
  profitCleared.value = false;
  profitSnapshot.value = undefined;
  profitError.value = undefined;
  profitLoading.value = true;
  try {
    const data = await api.orderProfitabilityRehearsal(company, order);
    if (!current()) return;
    if (!isProfitabilitySnapshot(data, company, order)) {
      profitError.value = "profitabilityRehearsal.unavailable";
      return;
    }
    profitSnapshot.value = data;
  } catch (reason) {
    if (!current()) return;
    profitDenied.value = reason instanceof ApiError && [401, 403, 404].includes(reason.status);
    profitError.value = profitDenied.value ? "profitabilityRehearsal.unavailable" : "loadFailed";
  } finally {
    if (current()) profitLoading.value = false;
  }
}

const rehearsalCustomers = ref<Pick<SalesCustomer, "customer_id" | "display_name">[]>([]);
const rehearsalSearch = ref("");
const rehearsalAppliedSearch = ref("");
const rehearsalHasMore = ref(false);
const rehearsalOptionsLoaded = ref(false);
const rehearsalCustomer = ref("");
const rehearsalCutoff = ref("");
const rehearsalToday = ref("");
const rehearsalSnapshot = ref<ReceivablesRehearsal>();
const rehearsalReadError = ref<"loadFailed" | "receivablesRehearsal.reviewNative">();
const rehearsalListError = ref(false);
const rehearsalListBusy = ref(false);
const rehearsalReadBusy = ref(false);
const rehearsalDenied = ref(false);
const validDay = /^\d{4}-\d{2}-\d{2}$/;
const dayMs = 86_400_000;
const bands = ["current", "days1to30", "days31to60", "days61to90", "daysOver90"] as const;

function utcCalendarDay(value: string) {
  if (!validDay.test(value)) return NaN;
  const date = new Date(value + "T00:00:00Z");
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value ? date.getTime() : NaN;
}

const invoiceBands = computed(() => {
  const snapshot = rehearsalSnapshot.value;
  if (!snapshot) return [];
  const cutoff = utcCalendarDay(snapshot.as_of);
  const dated = snapshot.invoices.map(row => {
    const days = Math.max(0, (cutoff - utcCalendarDay(row.due_date)) / dayMs);
    const band = days === 0 ? "current" : days <= 30 ? "days1to30" : days <= 60 ? "days31to60"
      : days <= 90 ? "days61to90" : "daysOver90";
    return { row, days, band };
  });
  return bands.map(band => ({ band, rows: dated.filter(row => row.band === band) })).filter(group => group.rows.length);
});
let listRevision = 0, readRevision = 0;
const eligibleRehearsal = computed(() => props.receivablesRehearsal === true && !rehearsalDenied.value);
const canReadRehearsal = computed(() => eligibleRehearsal.value && !rehearsalListBusy.value && !rehearsalReadBusy.value
  && rehearsalCustomers.value.some(row => row.customer_id === rehearsalCustomer.value)
  && validDay.test(rehearsalCutoff.value) && rehearsalCutoff.value <= rehearsalToday.value);

function explainRehearsalError(reason: unknown) {
  if (reason instanceof ApiError && ([401, 403].includes(reason.status) || reason.code === "receivables_rehearsal_unavailable")) {
    rehearsalDenied.value = true;
    rehearsalCustomers.value = [];
    rehearsalCustomer.value = rehearsalCutoff.value = rehearsalToday.value = "";
  }
}

async function loadRehearsalCustomers() {
  if (!active || !eligibleRehearsal.value || rehearsalListBusy.value) return;
  const company = props.companyId, revision = ++listRevision;
  const current = () => active && props.companyId === company && revision === listRevision;
  const search = rehearsalSearch.value.trim();
  const previousCustomer = rehearsalCustomer.value;
  rehearsalListBusy.value = true;
  rehearsalListError.value = false;
  rehearsalOptionsLoaded.value = false;
  rehearsalCustomers.value = [];
  rehearsalCustomer.value = "";
  rehearsalHasMore.value = false;
  try {
    const rows = await api.receivablesRehearsalOptions(company, search);
    if (!current()) return;
    if (rows?.company_id !== company || rows.search !== search || !validDay.test(rows.business_date)
      || typeof rows.has_more !== "boolean" || !Array.isArray(rows.customers)) throw Error("Invalid fixture customer list");
    rehearsalCustomers.value = rows.customers;
    if (previousCustomer && rows.customers.some(row => row.customer_id === previousCustomer)) {
      rehearsalCustomer.value = previousCustomer;
    }
    rehearsalToday.value = rows.business_date;
    if (!rehearsalCutoff.value || rehearsalCutoff.value > rows.business_date) rehearsalCutoff.value = rows.business_date;
    rehearsalAppliedSearch.value = search;
    rehearsalHasMore.value = rows.has_more;
    rehearsalOptionsLoaded.value = true;
  } catch (reason) {
    if (current()) {
      rehearsalCustomers.value = [];
      rehearsalListError.value = true;
      explainRehearsalError(reason);
    }
  } finally { if (current()) rehearsalListBusy.value = false; }
}

watch([rehearsalCustomer, rehearsalCutoff], () => {
  readRevision++;
  rehearsalReadBusy.value = false;
  rehearsalReadError.value = undefined;
  rehearsalSnapshot.value = undefined;
}, { flush: "sync" });

watch(() => [props.companyId, props.receivablesRehearsal] as const, () => {
  listRevision++;
  readRevision++;
  rehearsalCustomers.value = [];
  rehearsalCustomer.value = rehearsalCutoff.value = rehearsalToday.value = "";
  rehearsalSearch.value = rehearsalAppliedSearch.value = "";
  rehearsalHasMore.value = rehearsalOptionsLoaded.value = false;
  rehearsalSnapshot.value = undefined;
  rehearsalListBusy.value = rehearsalReadBusy.value = rehearsalListError.value = rehearsalDenied.value = false;
  rehearsalReadError.value = undefined;
  if (props.receivablesRehearsal === true) void loadRehearsalCustomers();
}, { immediate: true, flush: "sync" });

function trustworthyRehearsal(snapshot: ReceivablesRehearsal, company: string, customer: string, cutoff: string) {
  const money = (v: unknown): v is string => typeof v === "string" && /^\d+(?:\.\d+)?$/.test(v);
  const refText = (v: unknown): v is string => typeof v === "string" && v.trim().length > 0;
  const rowIdentity = (row: { voucher: string; currency: string } | null) =>
    row && refText(row.voucher) && typeof row.currency === "string" && /^[A-Z]{3}$/.test(row.currency);
  return snapshot?.company_id === company && snapshot.as_of === cutoff && snapshot.customer_id === customer
    && Number.isFinite(utcCalendarDay(cutoff))
    && Array.isArray(snapshot.invoices) && snapshot.invoices.every(row => rowIdentity(row)
      && typeof row.due_date === "string" && Number.isFinite(utcCalendarDay(row.due_date))
      && [row.billed, row.allocated_payments, row.allocated_credits, row.outstanding].every(money))
    && Array.isArray(snapshot.unallocated_receipts) && snapshot.unallocated_receipts.every(row => rowIdentity(row) && money(row.unused))
    && Array.isArray(snapshot.unallocated_credit_notes) && snapshot.unallocated_credit_notes.every(row =>
      rowIdentity(row) && refText(row.invoice) && money(row.unused));
}

async function readRehearsal() {
  if (!active || !canReadRehearsal.value) return;
  const company = props.companyId, customer = rehearsalCustomer.value, cutoff = rehearsalCutoff.value;
  const revision = ++readRevision;
  const current = () => active && props.companyId === company && revision === readRevision;
  rehearsalReadBusy.value = true;
  rehearsalReadError.value = undefined;
  rehearsalSnapshot.value = undefined;
  try {
    const snapshot = await api.receivablesRehearsal(company, customer, cutoff);
    if (!current()) return;
    if (!trustworthyRehearsal(snapshot, company, customer, cutoff)) throw Error("Mismatched receivables rehearsal result");
    rehearsalSnapshot.value = snapshot;
  } catch (reason) {
    if (current()) {
      rehearsalReadError.value = reason instanceof ApiError && reason.code === "receivables_unverified"
        ? "receivablesRehearsal.reviewNative" : "loadFailed";
      explainRehearsalError(reason);
    }
  } finally { if (current()) rehearsalReadBusy.value = false; }
}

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
    if (write && (!(failure instanceof ApiError) || failure.uncertain || failure.status >= 500
      || failure.code === "idempotency_conflict")) {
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
    <div v-if="props.profitabilityOrder" class="panel space-y-3" data-test="finance-profitability">
      <h3 class="font-semibold">{{ t("profitabilityRehearsal.title") }}</h3>
      <p>{{ t("profitabilityRehearsal.readOnly") }}</p>
      <button type="button" class="action" data-test="profitability-read"
        :disabled="profitLoading || profitDenied" @click="loadProfitability">{{ t("profitabilityRehearsal.read") }}</button>
      <p v-if="profitLoading" role="status">{{ t("loading") }}</p>
      <p v-if="profitCleared" role="status" data-test="profitability-cleared">{{ t("profitabilityRehearsal.cleared") }}</p>
      <p v-if="profitError" role="alert" data-test="profitability-error">{{ t(profitError) }}</p>
      <template v-if="profitSnapshot">
        <p v-if="profitSnapshot.missing_sources.length" role="status" data-test="profitability-missing">
          {{ t("profitabilityRehearsal.incomplete") }}
          <span v-for="source in profitSnapshot.missing_sources" :key="source" class="block">
            {{ t("profitabilityRehearsal.source_" + source) }}
          </span>
        </p>
        <dl class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div v-for="metric in profitMetrics" :key="metric">
            <dt>{{ t("profitabilityRehearsal." + metric) }}</dt>
            <dd :data-test="'profitability-' + metric">
              <bdi v-if="profitSnapshot[metric] !== null">{{ profitSnapshot[metric] }}
                {{ metric.endsWith("_pct") ? "%" : profitSnapshot.currency }}</bdi>
              <span v-else>{{ t("profitabilityRehearsal.notVerified") }}</span>
            </dd>
          </div>
        </dl>
      </template>
    </div>
    <SupplierPayablesRehearsal v-if="props.payablesRehearsal === true" :key="props.companyId" :company-id="props.companyId" />
    <div v-if="props.receivablesRehearsal === true" class="panel space-y-3" data-test="finance-rehearsal">
      <h3 class="font-semibold">{{ t("receivablesRehearsal.title") }}</h3>
      <p>{{ t("receivablesRehearsal.readOnly") }}</p>
      <p v-if="rehearsalDenied" role="alert">{{ t("receivablesRehearsal.unavailable") }}</p>
      <template v-else>
        <p v-if="rehearsalListBusy || rehearsalReadBusy" role="status">{{ t("loading") }}</p>
        <p v-if="rehearsalListError || rehearsalReadError" role="alert" data-test="receivables-rehearsal-error">
          {{ t(rehearsalReadError ?? "loadFailed") }}
        </p>
        <form class="flex flex-wrap items-end gap-3" @submit.prevent="loadRehearsalCustomers">
          <label>{{ t("receivablesRehearsal.search") }}
            <input v-model="rehearsalSearch" type="search" maxlength="80" autocomplete="off" class="field"
              data-test="receivables-rehearsal-search">
          </label>
          <button type="submit" class="action" :disabled="rehearsalListBusy"
            data-test="receivables-rehearsal-search-submit">{{ t(rehearsalListError ? "retry" : "receivablesRehearsal.search") }}</button>
        </form>
        <p v-if="rehearsalHasMore" role="status">{{ t("receivablesRehearsal.moreCustomers") }}</p>
        <p v-else-if="rehearsalOptionsLoaded && !rehearsalCustomers.length" role="status"
          data-test="receivables-rehearsal-no-customers">{{ t("receivablesRehearsal.noCustomers", { search: rehearsalAppliedSearch }) }}</p>
        <form v-if="rehearsalToday" class="flex flex-wrap items-end gap-3" @submit.prevent="readRehearsal">
          <label>{{ t("quoteCustomer") }}
            <select v-model="rehearsalCustomer" class="field" required data-test="receivables-rehearsal-customer">
              <option value="">{{ t("receivablesRehearsal.selectCustomer") }}</option>
              <option v-for="row in rehearsalCustomers" :key="row.customer_id" :value="row.customer_id">{{ row.display_name }}</option>
            </select>
          </label>
          <label>{{ t("receivablesRehearsal.asOf") }}
            <input v-model="rehearsalCutoff" type="date" :max="rehearsalToday" class="field" required
              data-test="receivables-rehearsal-date">
          </label>
          <button type="submit" class="action" :disabled="!canReadRehearsal" data-test="receivables-rehearsal-read">
            {{ t("receivablesRehearsal.read") }}
          </button>
        </form>
        <div v-if="rehearsalSnapshot" class="space-y-3" data-test="receivables-rehearsal-result">
          <p>{{ t("receivablesRehearsal.asOf") }} <bdi dir="ltr">{{ rehearsalSnapshot.as_of }}</bdi></p>
          <section>
            <h4 class="font-medium">{{ t("receivablesRehearsal.openInvoices") }}</h4>
            <p v-if="!rehearsalSnapshot.invoices.length">{{ t("receivablesRehearsal.none") }}</p>
            <div v-else class="space-y-3">
              <section v-for="group in invoiceBands" :key="group.band" data-test="receivables-rehearsal-band" :data-band="group.band">
                <h5 class="font-medium">{{ t("receivablesRehearsal." + group.band) }}</h5>
                <ul>
                  <li v-for="{ row, days } in group.rows" :key="row.voucher" data-test="receivables-rehearsal-invoice">
                    <p class="flex flex-wrap gap-x-3">
                      <bdi class="break-all">{{ row.voucher }}</bdi>
                      <span class="whitespace-nowrap">{{ t("receivablesRehearsal.due") }} <bdi dir="ltr">{{ row.due_date }}</bdi></span>
                      <span class="whitespace-nowrap" data-test="receivables-rehearsal-days-overdue">{{ t("receivablesRehearsal.daysOverdue", { days }) }}</span>
                    </p>
                    <dl class="flex flex-wrap gap-x-6 gap-y-1 text-sm">
                      <div><dt>{{ t("receivablesRehearsal.billed") }}</dt><dd><bdi dir="ltr">{{ row.billed }} {{ row.currency }}</bdi></dd></div>
                      <div><dt>{{ t("receivablesRehearsal.appliedPayments") }}</dt><dd><bdi dir="ltr">{{ row.allocated_payments }} {{ row.currency }}</bdi></dd></div>
                      <div><dt>{{ t("receivablesRehearsal.appliedCredits") }}</dt><dd><bdi dir="ltr">{{ row.allocated_credits }} {{ row.currency }}</bdi></dd></div>
                      <div><dt>{{ t("receivablesRehearsal.outstanding") }}</dt><dd><bdi dir="ltr">{{ row.outstanding }} {{ row.currency }}</bdi></dd></div>
                    </dl>
                  </li>
                </ul>
              </section>
            </div>
          </section>
          <section>
            <h4 class="font-medium">{{ t("receivablesRehearsal.receipts") }}</h4>
            <p v-if="!rehearsalSnapshot.unallocated_receipts.length">{{ t("receivablesRehearsal.none") }}</p>
            <ul v-else>
              <li v-for="row in rehearsalSnapshot.unallocated_receipts" :key="row.voucher" data-test="receivables-rehearsal-receipt">
                <bdi>{{ row.voucher }}</bdi> · <bdi dir="ltr">{{ row.unused }} {{ row.currency }}</bdi>
              </li>
            </ul>
          </section>
          <section>
            <h4 class="font-medium">{{ t("receivablesRehearsal.credits") }}</h4>
            <p v-if="!rehearsalSnapshot.unallocated_credit_notes.length">{{ t("receivablesRehearsal.none") }}</p>
            <ul v-else>
              <li v-for="row in rehearsalSnapshot.unallocated_credit_notes" :key="row.voucher" data-test="receivables-rehearsal-credit">
                <p class="flex flex-wrap gap-x-3">
                  <bdi class="break-all">{{ row.voucher }}</bdi>
                  <bdi class="whitespace-nowrap" dir="ltr">{{ row.unused }} {{ row.currency }}</bdi>
                </p>
                <p class="text-sm">{{ t("receivablesRehearsal.originalInvoice") }} <bdi class="break-all">{{ row.invoice }}</bdi></p>
              </li>
            </ul>
          </section>
        </div>
      </template>
    </div>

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
