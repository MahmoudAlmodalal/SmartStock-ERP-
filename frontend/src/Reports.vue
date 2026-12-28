<script setup lang="ts">
import LocalDate from "./LocalDate.vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, call, type ApiErrorCode, type OperationsSummary } from "./api";
import { dateFormat, displayDate, displaySiteTime, locale, numberFormat, t } from "./i18n";
import ManufacturingPlan from "./ManufacturingPlan.vue";

const props = defineProps<{ companyId: string; userLogin?: string; canSchedule?: boolean; canExportStock?: boolean }>();
const start = ref("");
const end = ref("");
const applied = ref([start.value, end.value]);
const summary = ref<OperationsSummary>();
const audit = ref<Awaited<ReturnType<typeof api.operationsAudit>>>();
const auditLastPage = computed(() => audit.value ? Math.max(1, Math.ceil(audit.value.total / audit.value.page_size)) : 1);
const auditBusy = ref(false);
const auditFailedPage = ref<number>();
const auditAccessError = ref<ApiErrorCode>();
const error = ref<ApiErrorCode | "loadFailed">();
const summaryAccessError = ref<ApiErrorCode>();
const busy = ref(false);
let active = true;
let ageingRevision = 0;
const ageingPending = ref(false);
const ageingCutoffChanged = ref(false);
watch(end, () => {
  ageingRevision++;
  if (ageingPending.value) ageingCutoffChanged.value = true;
}, { flush: "sync" });
onBeforeUnmount(() => { active = false; });
const card = "panel";
const button = "action";
const input = "field";
const num = (amount: string | number) => numberFormat.value.format(Number(amount));

function deniedReport(failure: unknown): ApiErrorCode | undefined {
  if (!(failure instanceof ApiError)) return;
  if (failure.code === "company_inactive" || failure.code === "authentication_required") return failure.code;
  if (failure.status === 401) return "authentication_required";
  if (failure.status === 403 || failure.code === "permission_denied") return "permission_denied";
}

async function run(action: () => Promise<void>) {
  if (busy.value || summaryAccessError.value) return;
  busy.value = true;
  error.value = undefined;
  try {
    await action();
  } catch (failure) {
    const denied = deniedReport(failure);
    if (denied) {
      summary.value = undefined;
      previous.value = undefined;
      previousRange.value = [];
      applied.value = [];
      summaryAccessError.value = denied;
    } else {
      error.value = failure instanceof ApiError && failure.status < 500
        && failure.code !== "network" && failure.code !== "server" ? failure.code : "loadFailed";
    }
  } finally {
    busy.value = false;
  }
}
const history = ref<Awaited<ReturnType<typeof api.backlog>>>();
const historyError = ref(false);
const historyAccessError = ref<ApiErrorCode>();
const historyBusy = ref(false);
async function loadHistory() {
  if (historyBusy.value || historyAccessError.value) return;
  historyBusy.value = true;
  historyError.value = false;
  try {
    history.value = await api.backlog(props.companyId);
  } catch (failure) {
    const denied = deniedReport(failure);
    if (denied) {
      history.value = undefined;
      historyAccessError.value = denied;
    } else {
      historyError.value = true;
    }
  } finally {
    historyBusy.value = false;
  }
}
const previous = ref<OperationsSummary>();
const previousRange = ref<string[]>([]);
const comparison = computed(() => {
  const now = summary.value, prior = previous.value;
  if (!now || !prior) return [];
  return (["sales","purchases"] as const).flatMap(key => {
    const currencies = new Set([...now[key], ...prior[key]].map(row => row.currency));
    return [...currencies].map(currency => {
      const amount = (source: OperationsSummary) => Number(source[key].find(row => row.currency === currency)?.total ?? 0);
      const a = amount(prior), b = amount(now);
      return { currency, title: key === "sales" ? "reportSales" : "reportPurchases", a, b, max: Math.max(1,Math.abs(a),Math.abs(b)) };
    });
  });
});
const compare = () => run(async () => {
  const [first,last] = applied.value.map(date => Date.parse(date));
  const iso = (time: number) => new Date(time).toISOString().slice(0,10);
  const from = iso(first - (last - first) - 86400000), to = iso(first - 86400000);
  previous.value = await api.operationsSummary(props.companyId,from,to);
  previousRange.value = [from, to];
});
const loadSummary = () => run(async () => {
  const period = [start.value, end.value] as const;
  summary.value = await api.operationsSummary(props.companyId, ...period);
  applied.value = [...period];
  previous.value = undefined;
});
async function loadAudit(page: number) {
  if (auditBusy.value) return;
  auditBusy.value = true;
  auditFailedPage.value = undefined;
  auditAccessError.value = undefined;
  try {
    audit.value = await api.operationsAudit(props.companyId, page);
  } catch (failure) {
    const denied = deniedReport(failure);
    if (denied) {
      audit.value = undefined;
      auditAccessError.value = denied;
      return;
    }
    auditFailedPage.value = page;
  } finally {
    auditBusy.value = false;
  }
}
const stockFormats = {
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pdf: "application/pdf",
};
let documentRevision = 0;
watch(() => [props.canExportStock, props.companyId, props.userLogin, locale.value], () => {
  documentRevision++;
}, { flush: "sync" });

const downloadStock = (format: keyof typeof stockFormats) => run(async () => {
  if (!props.canExportStock) return;
  const revision = documentRevision;
  const request = { company_id: props.companyId, locale: locale.value, format };
  const { data } = await call<typeof request & { filename: string; file_base64: string }>(
    "GET", "stock_report_document", request, "no-store",
  );
  if (!active || documentRevision !== revision) return;
  if (data.company_id !== request.company_id || data.locale !== request.locale || data.format !== format ||
      data.filename !== "stock-report." + format || typeof data.file_base64 !== "string")
    throw new ApiError("server", 502, "Stock document scope changed.");
  const binary = atob(data.file_base64);
  if (!binary.startsWith(format === "pdf" ? "%PDF-" : "PK\x03\x04"))
    throw new ApiError("server", 502, "Invalid stock document.");
  saveFile(new Blob([Uint8Array.from(binary, c => c.charCodeAt(0))], { type: stockFormats[format] }), data.filename);
});

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const downloadAgeing = () => run(async () => {
  const company = props.companyId;
  const cutoff = end.value;
  if (!cutoff || !summary.value || cutoff > summary.value.business_date) return;
  const revision = ageingRevision;
  ageingCutoffChanged.value = false;
  ageingPending.value = true;
  const current = () => active && props.companyId === company && ageingRevision === revision;
  let report: Awaited<ReturnType<typeof api.stockAgeing>>;
  try {
    report = await api.stockAgeing(company, cutoff);
  } catch (failure) {
    if (current() || (active && props.companyId === company && deniedReport(failure))) throw failure;
    return;
  } finally {
    ageingPending.value = false;
  }
  if (!current()) return;
  if (report?.company_id !== company || report.as_of !== cutoff
      || report.filename !== `stock-ageing-${cutoff}.csv` || typeof report.csv !== "string") {
    throw new ApiError("server", 502, "The export did not match the requested company or cutoff.");
  }
  saveFile(new Blob(["\ufeff" + report.csv], { type: "text/csv" }), report.filename);
});
const loadInitialSummary = () => run(async () => {
  const initial = await api.operationsSummary(props.companyId);
  summary.value = initial;
  start.value = initial.period_start;
  end.value = initial.period_end;
  applied.value = [initial.period_start, initial.period_end];
});
onMounted(() => {
  void loadInitialSummary();
  void loadAudit(1);
  void loadHistory();
});
</script>

<template>
  <section class="space-y-4" data-test="reports">
    <h2 class="text-xl font-semibold">{{ t("navReports") }}</h2>
    <p v-if="busy && !summary" role="status" data-test="reports-summary-loading">{{ t("reportLoadingSummary") }}</p>
    <p v-if="summaryAccessError" role="alert" data-test="reports-summary-access-error">{{ t("errors." + summaryAccessError) }}</p>
    <div v-else-if="error" class="space-y-2">
      <p role="alert">{{ t(error === "loadFailed" ? error : "errors." + error) }}</p>
      <button v-if="!summary" type="button" :class="button" :disabled="busy"
        data-test="reports-summary-retry" @click="loadInitialSummary">{{ t("reportRetrySummary") }}</button>
    </div>
    <details class="panel" data-test="reports-backlog-history" :aria-busy="historyBusy">
      <summary class="cursor-pointer">{{ t("backlog") }}</summary>
      <p v-if="historyAccessError" role="alert" data-test="reports-backlog-access-error">{{ t("errors." + historyAccessError) }}</p>
      <div v-else-if="historyError" class="space-y-2">
        <p role="alert">{{ t("loadFailed") }}</p>
        <button type="button" :class="button" :disabled="historyBusy" data-test="reports-backlog-retry"
          @click="loadHistory">{{ t("reportRetryBacklog") }}</button>
      </div>
      <p v-if="!history && historyBusy" role="status">{{ t("loading") }}</p>
      <p v-else-if="history && !history.length">{{ t("noHistory") }}</p>
      <table v-else-if="history" class="w-full text-start">
        <thead><tr><th>{{ t("backlog") }}</th><th>{{ t("reportOpenOrders") }}</th><th>{{ t("reportOpenPurchases") }}</th></tr></thead>
        <tbody><template v-for="(row,i) in history" :key="row.day">
          <tr v-if="i && Date.parse(history[i-1].day)-Date.parse(row.day)>86400000"><td colspan="3">{{ t("noHistory") }}</td></tr>
          <tr class="text-center"><td :title="displayDate(row.captured)">{{ displayDate(row.day) }}</td><td>{{ num(row.orders) }}</td><td>{{ num(row.purchases) }}</td></tr>
        </template></tbody>
      </table>
    </details>
    <template v-if="summary">
      <div :class="card">
        <dl class="grid grid-cols-2 gap-3 sm:grid-cols-3">
          <div><dt>{{ t("reportOpenOrders") }}</dt><dd class="text-xl font-semibold">{{ num(summary.orders_waiting) }}</dd></div>
          <div><dt>{{ t("reportOpenPurchases") }}</dt><dd class="text-xl font-semibold">{{ num(summary.supplier_orders_waiting) }}</dd></div>
          <div><dt>{{ t("statOnHand") }}</dt><dd class="text-xl font-semibold">{{ num(summary.stock.on_hand) }}</dd></div>
          <div><dt>{{ t("statReserved") }}</dt><dd class="text-xl font-semibold">{{ num(summary.stock.reserved) }}</dd></div>
          <div><dt>{{ t("statQuarantine") }}</dt><dd class="text-xl font-semibold">{{ num(summary.stock.unavailable) }}</dd></div>
          <div v-if="summary.stock.value"><dt>{{ t("reportStockValue") }}</dt><dd class="text-xl font-semibold">{{ num(summary.stock.value) }} {{ summary.stock.currency }}</dd></div>
        </dl>
        <div v-if="canExportStock" class="mt-3 flex flex-wrap items-center gap-2">
          <span>{{ t("navStock") }}</span>
          <button v-for="(_, format) in stockFormats" :key="format" :data-test="'stock-' + format"
            type="button" :class="button" :disabled="busy" @click="downloadStock(format)">
            {{ t("downloadFile") }} <bdi>{{ format.toUpperCase() }}</bdi>
          </button>
        </div>
      </div>
      <div :class="card">
        <form class="flex flex-wrap items-end gap-3" @submit.prevent="loadSummary" data-test="reports-summary-period">
          <label>{{ t("datevStart") }}<LocalDate data-test="report-start" v-model="start" type="date" :class="input" required /></label>
          <label>{{ t("datevEnd") }}<LocalDate data-test="report-end" v-model="end" type="date" :min="start" :class="input" required /></label>
          <button data-test="report-apply" :class="button" :disabled="busy">{{ t("reportApplyPeriod") }}</button>
          <button type="button" :class="button" :disabled="busy || !end || end > summary.business_date" @click="downloadAgeing">{{ t("reportDownloadAgeing") }}</button>
        </form>
        <p v-if="ageingCutoffChanged" class="subtle mt-2" role="status" data-test="reports-ageing-date-changed">
          {{ t("reportAgeingDateChanged") }}
        </p>
        <button class="action mt-3" :disabled="busy" @click="compare">{{ t("compare") }} · {{ t("priorPeriod") }}</button>
        <div v-if="previous" class="comparison mt-3">
          <p dir="ltr">{{ previousRange.map(displayDate).join(" – ") }}</p>
          <p v-if="!comparison.length">{{ t("reportNoPostings") }}</p>
          <section v-for="row in comparison" :key="row.title + row.currency">
            <strong>{{ t(row.title) }} · {{ row.currency }}</strong>
            <p>{{ t("priorPeriod") }} <b>{{ num(row.a) }}</b></p>
            <meter :aria-label="t('priorPeriod')" :max="row.max" :value="Math.abs(row.a)"/>
            <p>{{ t("currentPeriod") }} <b>{{ num(row.b) }}</b></p>
            <meter :aria-label="t('currentPeriod')" :max="row.max" :value="Math.abs(row.b)"/>
            <p>Δ {{ num(row.b-row.a) }} {{ row.currency }}</p>
          </section>
        </div>
        <p class="subtle mt-4" dir="ltr">{{ applied.map(displayDate).join(" – ") }}</p>
        <dl class="mt-3 grid grid-cols-2 gap-3">
          <div v-for="(totals, review) in { reportSales: summary.sales, reportPurchases: summary.purchases }" :key="review">
            <dt class="font-medium">{{ t(review) }}</dt>
            <dd v-for="row in totals" :key="row.currency">{{ num(row.total) }} {{ row.currency }}</dd>
            <dd v-if="totals[0]?.base_currency">{{ t("quickTotal") }} · {{ num(totals[0].base_total!) }} {{ totals[0].base_currency }}</dd>
            <dd v-if="!totals.length">{{ t("reportNoPostings") }}</dd>
          </div>
        </dl>
      </div>
    </template>
    <ManufacturingPlan v-if="canSchedule" :class="card" :company-id="companyId"
      :business-date="summary?.business_date" :user-login="userLogin" :input="input" :button="button" />
    <div v-if="audit || auditBusy || auditAccessError || auditFailedPage !== undefined" :class="card" data-test="reports-audit">
      <h3 class="font-semibold">{{ t("reportAudit") }}</h3>
      <p v-if="auditBusy" role="status" data-test="reports-audit-loading">{{ t("loading") }}</p>
      <p v-if="auditAccessError" role="alert" data-test="reports-audit-access-error">{{ t("errors." + auditAccessError) }}</p>
      <div v-else-if="auditFailedPage !== undefined" class="space-y-2">
        <p role="alert">{{ t("loadFailed") }}</p>
        <button type="button" :class="button" :disabled="auditBusy" data-test="reports-audit-retry"
          @click="loadAudit(auditFailedPage ?? 1)">{{ t("reportRetryAudit") }}</button>
      </div>
      <p v-if="audit && !audit.rows.length">{{ t("reportNoAudit") }}</p>
      <ul v-else-if="audit" class="mt-2 divide-y divide-slate-300 text-sm dark:divide-slate-700">
        <li v-for="row in audit.rows" :key="row.name" class="py-2">
          <time>{{ displaySiteTime(row.creation) }}</time> · {{ row.actor }}<br>
          <span class="font-medium">{{ row.action }}</span> · {{ row.target_user }}
        </li>
      </ul>
      <nav v-if="audit && (auditLastPage > 1 || audit.page > 1)" :aria-label="t('reportAudit')"
        class="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" :class="button" :disabled="auditBusy || audit.page <= 1" @click="loadAudit(audit.page - 1)">{{ t("reportPrevious") }}</button>
        <span aria-live="polite" data-test="reports-audit-page">{{ t("ordersPage", { page: audit.page, pages: Math.max(audit.page, auditLastPage) }) }}</span>
        <button type="button" :class="button" :disabled="auditBusy || audit.page >= auditLastPage" @click="loadAudit(audit.page + 1)">{{ t("reportNext") }}</button>
      </nav>
    </div>
  </section>
</template>
