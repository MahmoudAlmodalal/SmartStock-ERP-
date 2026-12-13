<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type OperationsSummary } from "./api";
import { dateFormat, numberFormat, t } from "./i18n";
import ManufacturingPlan from "./ManufacturingPlan.vue";

const props = defineProps<{ companyId: string; userLogin?: string; canSchedule?: boolean }>();
const start = ref("");
const end = ref("");
const summary = ref<OperationsSummary>();
const audit = ref<Awaited<ReturnType<typeof api.operationsAudit>>>();
const error = ref<ApiError>();
const busy = ref(false);
let active = true;
onBeforeUnmount(() => { active = false; });
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";
const button = "min-h-11 rounded border border-slate-500 px-3 font-medium disabled:opacity-50";
const input = "mt-1 block w-full min-h-11 rounded border border-slate-500 bg-white px-3 dark:bg-slate-900";
const num = (amount: string | number) => numberFormat.value.format(Number(amount));

async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = undefined;
  try {
    await action();
  } catch (failure) {
    error.value = failure as ApiError;
  } finally {
    busy.value = false;
  }
}
const loadSummary = () => run(async () => {
  summary.value = await api.operationsSummary(props.companyId, start.value, end.value);
});
const loadAudit = (page: number) => run(async () => {
  audit.value = await api.operationsAudit(props.companyId, page);
});
const downloadAgeing = () => run(async () => {
  const company = props.companyId;
  const cutoff = end.value;
  if (!cutoff || !summary.value || cutoff > summary.value.business_date) return;
  const report = await api.stockAgeing(company, cutoff);
  if (!active || props.companyId !== company) return;
  const url = URL.createObjectURL(new Blob(["\ufeff" + report.csv], { type: "text/csv" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = report.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
onMounted(() => run(async () => {
  const [initial, history] = await Promise.all([
    api.operationsSummary(props.companyId), api.operationsAudit(props.companyId, 1),
  ]);
  summary.value = initial;
  audit.value = history;
  start.value = initial.period_start;
  end.value = initial.period_end;
}));
</script>

<template>
  <section class="space-y-4" data-test="reports">
    <h2 class="text-xl font-semibold">{{ t("navReports") }}</h2>
    <p v-if="error" role="alert">{{ t("errors." + error.code) }}</p>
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
      </div>
      <div :class="card">
        <form class="flex flex-wrap items-end gap-3" @submit.prevent="loadSummary">
          <label>{{ t("datevStart") }}<input v-model="start" type="date" :class="input" required></label>
          <label>{{ t("datevEnd") }}<input v-model="end" type="date" :min="start" :class="input" required></label>
          <button :class="button" :disabled="busy">{{ t("reportApplyPeriod") }}</button>
          <button type="button" :class="button" :disabled="busy || !end || end > summary.business_date" @click="downloadAgeing">{{ t("reportDownloadAgeing") }}</button>
        </form>
        <dl class="mt-3 grid grid-cols-2 gap-3">
          <div v-for="(totals, review) in { reportSales: summary.sales, reportPurchases: summary.purchases }" :key="review">
            <dt class="font-medium">{{ t(review) }}</dt>
            <dd v-for="row in totals" :key="row.currency">{{ num(row.total) }} {{ row.currency }}</dd>
            <dd v-if="!totals.length">{{ t("reportNoPostings") }}</dd>
          </div>
        </dl>
      </div>
    </template>
    <ManufacturingPlan v-if="canSchedule" :class="card" :company-id="companyId"
      :business-date="summary?.business_date" :user-login="userLogin" :input="input" :button="button" />
    <div v-if="audit" :class="card">
      <h3 class="font-semibold">{{ t("reportAudit") }}</h3>
      <p v-if="!audit.rows.length">{{ t("reportNoAudit") }}</p>
      <ul v-else class="mt-2 divide-y divide-slate-300 text-sm dark:divide-slate-700">
        <li v-for="row in audit.rows" :key="row.name" class="py-2">
          <time>{{ dateFormat.format(new Date(row.creation.replace(' ', 'T'))) }}</time> · {{ row.actor }}<br>
          <span class="font-medium">{{ row.action }}</span> · {{ row.target_user }}
        </li>
      </ul>
      <div v-if="audit.total > audit.page_size" class="mt-3 flex gap-2">
        <button type="button" :class="button" :disabled="busy || audit.page <= 1" @click="loadAudit(audit.page - 1)">{{ t("reportPrevious") }}</button>
        <button type="button" :class="button" :disabled="busy || audit.page * audit.page_size >= audit.total" @click="loadAudit(audit.page + 1)">{{ t("reportNext") }}</button>
      </div>
    </div>
  </section>
</template>
