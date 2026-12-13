<script setup lang="ts">
import { ref, watch } from "vue";
import { api, type ApiError, type ManufacturingOverview } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; businessDate?: string; input: string; button: string }>();
const start = ref("");
const end = ref("");
watch(() => props.businessDate, (day) => {
  if (!day) return;
  // Initial defaults use the ERPNext site day, not UTC in the browser.
  if (!start.value) start.value = day.slice(0, 8) + "01";
  if (!end.value) end.value = day;
}, { immediate: true });
const report = ref<ManufacturingOverview | null>(null);
const busy = ref(false);
const error = ref<ApiError | null>(null);
const selected = ref("");
const value = (amount: string | null) => amount === null ? "–" : numberFormat.value.format(Number(amount));
const arranging = ref(false);
const search = ref("");
const bom = ref("");
const planned = ref("");
const quantity = ref(1);
const choices = ref<{ name: string; item_name: string }[]>([]);
const scheduled = ref<Awaited<ReturnType<typeof api.scheduleBuild>> | null>(null);
const refs = new Map<string, string>();

async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}
const load = () => run(async () => {
  if (!start.value || !end.value) return;
  report.value = await api.manufacturingOverview(props.companyId, start.value, end.value);
  selected.value = "";
});
const findBoms = () => run(async () => {
  choices.value = (await api.manufacturingBoms(props.companyId, search.value.trim())).boms;
  if (!choices.value.some((candidate) => candidate.name === bom.value)) bom.value = "";
});
function toggleSchedule() {
  arranging.value = !arranging.value;
  if (arranging.value && !choices.value.length) void findBoms();
}
const schedule = () => run(async () => {
  const body = { company_id: props.companyId, bom: bom.value, quantity: quantity.value, planned_start: planned.value };
  const key = JSON.stringify(body);
  const reference = refs.get(key) ?? crypto.randomUUID();
  refs.set(key, reference);
  scheduled.value = await api.scheduleBuild({ ...body, operation_reference: reference });
  refs.delete(key);
  if (scheduled.value.work_order) {
    arranging.value = false;
    const day = body.planned_start.slice(0, 10);
    if (day < start.value || day > end.value) start.value = end.value = day;
    report.value = await api.manufacturingOverview(props.companyId, start.value, end.value);
    selected.value = scheduled.value.work_order;
  }
});
</script>

<template>
  <section class="space-y-3" data-test="manufacturing-plan">
    <h3 class="font-semibold">{{ t("manufacturingTitle") }}</h3>
    <form class="flex flex-wrap items-end gap-2" @submit.prevent="load">
      <label>{{ t("datevStart") }}<input v-model="start" :class="input" type="date" required data-test="planning-period-start"></label>
      <label>{{ t("datevEnd") }}<input v-model="end" :class="input" type="date" :min="start" required data-test="planning-period-end"></label>
      <button :class="button" :disabled="busy || !start || !end">{{ t("reportApplyPeriod") }}</button>
      <button type="button" :class="button" :aria-expanded="arranging" :disabled="busy" @click="toggleSchedule">{{ t("manufacturingScheduleBuild") }}</button>
    </form>
    <template v-if="arranging">
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="findBoms">
        <label>{{ t("manufacturingFindBom") }}<input v-model="search" :class="input" maxlength="100"></label>
        <button :class="button" :disabled="busy">{{ t("manufacturingSearch") }}</button>
      </form>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="schedule">
        <label>{{ t("manufacturingBom") }}
          <select v-model="bom" :class="input" required data-test="planning-bom">
            <option value="">–</option>
            <option v-for="entry in choices" :key="entry.name" :value="entry.name">{{ entry.item_name }} · {{ entry.name }}</option>
          </select>
        </label>
        <label>{{ t("quantity") }}<input v-model.number="quantity" :class="input" type="number" min="1" max="9999" step="1" required></label>
        <label>{{ t("manufacturingStart") }}<input v-model="planned" :class="input" type="datetime-local" required data-test="planning-time"></label>
        <button :class="button" :disabled="busy">{{ t("manufacturingRelease") }}</button>
      </form>
    </template>
    <p v-if="scheduled?.work_order" role="status">{{ t("manufacturingReleased") }} <span class="code">{{ scheduled.work_order }}</span></p>
    <ul v-if="scheduled?.shortages.length" role="status" class="space-y-1 text-amber-900 dark:text-amber-200">
      <li v-for="shortage in scheduled.shortages" :key="shortage.item_code">{{ t("orderMissing") }} · {{ shortage.item_code }} × {{ shortage.missing }}</li>
    </ul>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <p v-if="report && !report.work_orders.length">{{ t("manufacturingEmpty") }}</p>
    <template v-if="report?.capacity.length">
      <h4 class="font-medium">{{ t("manufacturingCapacity") }}</h4>
      <ul class="space-y-1 text-sm">
        <li v-for="slot in report.capacity" :key="slot.workstation + slot.date">
          {{ slot.workstation }} · {{ slot.date }} · {{ t("manufacturingLoad", { planned: value(slot.scheduled_minutes), capacity: value(slot.capacity_minutes) }) }}
        </li>
      </ul>
    </template>
    <ul v-if="report?.work_orders.length" class="space-y-2">
      <li v-for="work in report.work_orders" :key="work.work_order" class="rounded border border-slate-300 p-3 dark:border-slate-600">
        <button type="button" :class="button" :aria-expanded="selected === work.work_order" @click="selected = selected === work.work_order ? '' : work.work_order">
          <span class="code">{{ work.work_order }}</span> · {{ work.sku }} · {{ t("manufacturingProduced", { actual: value(work.produced_quantity), planned: value(work.quantity) }) }}
        </button>
        <div v-if="selected === work.work_order" class="mt-2 space-y-2 text-sm">
          <p v-if="work.planned_start">{{ t("manufacturingScheduled") }} {{ work.planned_start }}<template v-if="work.planned_end"> · {{ work.planned_end }}</template></p>
          <table class="w-full text-start">
            <thead>
              <tr><th class="text-start">{{ t("manufacturingCost") }}</th><th class="text-end">{{ t("manufacturingPlanned") }} {{ report.currency }}</th><th class="text-end">{{ t("manufacturingActual") }} {{ report.currency }}</th></tr>
            </thead>
            <tbody>
              <tr><th class="text-start font-normal">{{ t("manufacturingMaterial") }}</th><td class="text-end">{{ value(work.planned_material) }}</td><td class="text-end">{{ value(work.actual_material) }}</td></tr>
              <tr><th class="text-start font-normal">{{ t("manufacturingLabor") }}</th><td class="text-end">{{ value(work.planned_labor) }}</td><td class="text-end">{{ value(work.actual_labor) }}</td></tr>
              <tr><th class="text-start font-normal">{{ t("manufacturingAdditional") }}</th><td class="text-end">–</td><td class="text-end">{{ value(work.additional_cost) }}</td></tr>
            </tbody>
          </table>
          <ul class="space-y-1">
            <li v-for="op in work.operations" :key="op.job_card + op.from_time">
              <span class="code">{{ op.job_card }}</span> · {{ op.operation }} · {{ op.workstation }} · {{ op.from_time }} – {{ op.to_time }}
            </li>
          </ul>
        </div>
      </li>
    </ul>
  </section>
</template>
