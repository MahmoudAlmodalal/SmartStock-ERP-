<script setup lang="ts">
import LocalDate from "./LocalDate.vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type ManufacturingOverview } from "./api";
import { displayDate, numberFormat, t } from "./i18n";
import { wholeUnitQuantity } from "./unit-quantity";

const props = defineProps<{ companyId: string; userLogin?: string; businessDate?: string; input: string; button: string }>();
const start = ref("");
const end = ref("");
watch(() => props.businessDate, (day) => {
  if (!day) return;
  // Initial defaults use the ERPNext site day, not UTC in the browser.
  if (!start.value) start.value = day.slice(0, 8) + "01";
  if (!end.value) end.value = day;
}, { immediate: true });
const displayed = ref<{ start: string; end: string; report: ManufacturingOverview } | null>(null);
const report = computed(() => displayed.value?.report ?? null);
const workQuery = ref("");
const visibleWorkOrders = computed(() => {
  const rows = report.value?.work_orders ?? [];
  const term = workQuery.value.trim().toLowerCase();
  return term ? rows.filter(row => [row.work_order, row.sku].some(value => value.toLowerCase().includes(term))) : rows;
});
const capacityRows = computed(() => (report.value?.capacity ?? []).map(slot => {
  const scheduled = Number(slot.scheduled_minutes), available = Number(slot.capacity_minutes);
  const warning = scheduled > available
    ? (available === 0 ? "manufacturingNoDailyCapacity" : "manufacturingOverDailyCapacity")
    : null;
  return { ...slot, warning };
}));
const busy = ref(false);
const error = ref<ApiError | null>(null);
const selected = ref("");
const value = (amount: string | null) => amount === null ? "–" : numberFormat.value.format(Number(amount));
const arranging = ref(false);
const planDenied = ref(false);
const search = ref("");
const bomQuery = computed(() => search.value.trim());
let bomSearchRevision = 0;
let bomAccessScope = 0;
watch(bomQuery, () => { bomSearchRevision++; }, { flush: "sync" });
watch(() => props.companyId, () => { bomSearchRevision++; bomAccessScope++; }, { flush: "sync" });
onBeforeUnmount(() => { bomSearchRevision++; bomAccessScope++; });
const bom = ref("");
const planned = ref("");
const quantity = ref("1");
const releaseQuantity = computed(() => {
  const units = wholeUnitQuantity(quantity.value);
  return units !== null && units >= 1 && units <= 9999 ? units : null;
});
const choices = ref<{ name: string; item_name: string }[]>([]);
const scheduled = ref<Awaited<ReturnType<typeof api.scheduleBuild>> | null>(null);
type ReleasedLookup = { start: string; end: string; work: string };
type ScheduleRequest = Parameters<typeof api.scheduleBuild>[0];
type PendingBuild = { request: ScheduleRequest; label: string; released?: ReleasedLookup };
const releasedRefresh = ref<(ReleasedLookup & { build: PendingBuild }) | null>(null);
const pending = ref<PendingBuild | null>(null);
const settled = ref(false);
const storageIssue = ref<"blocked" | "cleanup" | null>(null);
const pendingKey = `smartstock:pending-build:${props.companyId}:${props.userLogin ?? ""}`;

function readPending(): PendingBuild | null {
  const value = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null") as PendingBuild | null;
  if (value && (value.request?.company_id !== props.companyId || typeof value.request.operation_reference !== "string"
    || typeof value.request.bom !== "string" || typeof value.request.planned_start !== "string"
    || !Number.isInteger(value.request.quantity) || typeof value.label !== "string")) throw new Error("Invalid pending build.");
  if (value?.released) {
    const { start, end, work } = value.released;
    const day = value.request.planned_start.slice(0, 10);
    const days = (Date.parse(end) - Date.parse(start)) / 86400000;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end) ||
        !(days >= 0 && days <= 90) || day < start || day > end ||
        typeof work !== "string" || !work.trim() || work.length > 140) throw new Error("Invalid released build.");
  }
  return value;
}
function reopenReleased(build: PendingBuild, lookup: ReleasedLookup) {
  start.value = lookup.start;
  end.value = lookup.end;
  releasedRefresh.value = { ...lookup, build };
}
onMounted(() => {
  try {
    const saved = readPending();
    if (saved?.released) reopenReleased(saved, saved.released);
    else pending.value = saved;
  } catch { storageIssue.value = "blocked"; }
});

async function run(action: () => Promise<void>) {
  if (busy.value) return;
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
function isDenied(failure: unknown) {
  return failure instanceof ApiError && ([401, 403].includes(failure.status) ||
    ["authentication_required", "permission_denied", "company_inactive"].includes(failure.code));
}

async function readPlan(range: { start: string; end: string }) {
  try {
    const fresh = await api.manufacturingOverview(props.companyId, range.start, range.end);
    planDenied.value = false;
    return fresh;
  } catch (failure) {
    // Retain the last verified period only for a transient read failure.
    if (isDenied(failure)) {
      planDenied.value = true;
      displayed.value = null;
      selected.value = "";
      workQuery.value = "";
      choices.value = [];
      bom.value = "";
      arranging.value = false;
    }
    throw failure;
  }
}

const load = () => run(async () => {
  if (releasedRefresh.value || !start.value || !end.value) return;
  const period = { start: start.value, end: end.value };
  const report = await readPlan(period);
  displayed.value = { ...period, report };
  selected.value = "";
});
const findBoms = () => run(async () => {
  const revision = ++bomSearchRevision;
  const scope = bomAccessScope;
  const query = bomQuery.value;
  try {
    const result = await api.manufacturingBoms(props.companyId, query);
    if (revision !== bomSearchRevision) return;
    choices.value = result.boms;
    if (!choices.value.some((candidate) => candidate.name === bom.value)) bom.value = "";
  } catch (failure) {
    if (scope !== bomAccessScope) return;
    const denied = isDenied(failure);
    if (denied) {
      choices.value = [];
      bom.value = "";
    }
    if (denied || revision === bomSearchRevision) throw failure;
  }
});
function toggleSchedule() {
  if (pending.value || releasedRefresh.value || busy.value || planDenied.value) return;
  arranging.value = !arranging.value;
  if (arranging.value && !choices.value.length) void findBoms();
}
function clearBuild(build: PendingBuild) {
  try {
    const recorded = readPending();
    if (recorded && recorded.request.operation_reference !== build.request.operation_reference) {
      pending.value = recorded;
    } else {
      if (recorded) {
        try { sessionStorage.removeItem(pendingKey); }
        catch { sessionStorage.setItem(pendingKey, "null"); }
      }
      pending.value = null;
    }
    settled.value = false;
    storageIssue.value = null;
  } catch {
    storageIssue.value = "cleanup";
  }
}

function restoreDraft(build: PendingBuild) {
  const request = build.request;
  if (!choices.value.some(row => row.name === request.bom)) {
    choices.value = [...choices.value, { name: request.bom, item_name: build.label }];
  }
  bom.value = request.bom;
  planned.value = request.planned_start;
  quantity.value = String(request.quantity);
  arranging.value = true;
}

async function refreshReleased() {
  const lookup = releasedRefresh.value;
  if (!lookup) return;
  const updated = await readPlan(lookup);
  if (!Array.isArray(updated?.work_orders) || !updated.work_orders.some(row => row.work_order === lookup.work)) {
    throw new ApiError("server", 502, "Released work order not yet visible in the plan.");
  }
  displayed.value = { start: lookup.start, end: lookup.end, report: updated };
  workQuery.value = "";
  selected.value = lookup.work;
  clearBuild(lookup.build);
  if (storageIssue.value !== "cleanup") releasedRefresh.value = null;
}
const retryReleased = () => run(refreshReleased);

const sendBuild = (build: PendingBuild) => run(async () => {
  let reply: Awaited<ReturnType<typeof api.scheduleBuild>>;
  try {
    reply = await api.scheduleBuild(build.request);
    if (!reply || !["released", "awaiting_stock"].includes(reply.status)
      || (reply.status === "released" && !reply.work_order)) throw new ApiError("server", 502, "Missing build confirmation.");
  } catch (failure) {
    // A structured gateway error can arrive after the production work order was released.
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["authentication_required", "permission_denied", "idempotency_conflict"].includes(failure.code)) {
      restoreDraft(build);
      settled.value = true;
      clearBuild(build);
    }
    throw failure;
  }
  scheduled.value = reply;
  settled.value = true;
  if (!reply.work_order) {
    restoreDraft(build);
    clearBuild(build);
    return;
  }
  arranging.value = false;
  const day = build.request.planned_start.slice(0, 10);
  const rangeDays = (Date.parse(end.value) - Date.parse(start.value)) / 86400000;
  const withinPeriod = rangeDays >= 0 && rangeDays <= 90 && day >= start.value && day <= end.value;
  const lookup = { start: withinPeriod ? start.value : day, end: withinPeriod ? end.value : day, work: reply.work_order };
  const acknowledged = { ...build, released: lookup };
  try {
    const original = readPending();
    if (!original || original.request.operation_reference === build.request.operation_reference) {
      sessionStorage.setItem(pendingKey, JSON.stringify(acknowledged));
    }
  } catch {
    // If replacing the old draft fails, keep its exact reference for a safe replay after reload.
    storageIssue.value = "cleanup";
  }
  pending.value = null;
  reopenReleased(acknowledged, lookup);
  await refreshReleased();
});

function schedule() {
  const units = releaseQuantity.value;
  if (busy.value || pending.value || releasedRefresh.value || planDenied.value || !bom.value || !planned.value || units === null) return;
  storageIssue.value = null;
  const build: PendingBuild = {
    request: { company_id: props.companyId, bom: bom.value, quantity: units,
      planned_start: planned.value, operation_reference: crypto.randomUUID() },
    label: choices.value.find(row => row.name === bom.value)?.item_name ?? bom.value,
  };
  try {
    const saved = readPending();
    if (saved) { pending.value = saved; return; }
    sessionStorage.setItem(pendingKey, JSON.stringify(build));
  } catch {
    storageIssue.value = "blocked";
    return;
  }
  pending.value = build;
  scheduled.value = null;
  return sendBuild(build);
}

function retryBuild() {
  if (busy.value || !pending.value) return;
  if (settled.value) { clearBuild(pending.value); return; }
  storageIssue.value = null;
  return sendBuild(pending.value);
}
</script>

<template>
  <section class="space-y-3" data-test="manufacturing-plan">
    <h3 class="font-semibold">{{ t("manufacturingTitle") }}</h3>
    <form class="flex flex-wrap items-end gap-2" @submit.prevent="load">
      <label>{{ t("datevStart") }}<LocalDate v-model="start" :class="input" type="date" required :disabled="!!releasedRefresh" data-test="planning-period-start" /></label>
      <label>{{ t("datevEnd") }}<LocalDate v-model="end" :class="input" type="date" :min="start" required :disabled="!!releasedRefresh" data-test="planning-period-end" /></label>
      <button :class="button" :disabled="busy || !!releasedRefresh || !start || !end">{{ t("reportApplyPeriod") }}</button>
      <button type="button" :class="button" :aria-expanded="arranging" :disabled="busy || !!pending || !!releasedRefresh || planDenied" data-test="planning-schedule-open" @click="toggleSchedule">{{ t("manufacturingScheduleBuild") }}</button>
    </form>
    <p v-if="storageIssue" role="alert" data-test="planning-storage-error">{{ t(storageIssue === "cleanup" ? "manufacturingCleanupError" : "manufacturingStorageError") }}</p>
    <div v-if="pending" class="space-y-2" data-test="planning-pending">
      <p v-if="!settled" role="status">{{ t("manufacturingPending") }}</p>
      <p>{{ pending.label }} × {{ pending.request.quantity }} · <bdi>{{ displayDate(pending.request.planned_start) }}</bdi></p>
      <button type="button" :class="button" :disabled="busy" data-test="planning-retry" @click="retryBuild">
        {{ t(settled ? "quoteRetryCleanup" : "manufacturingRetry") }}
      </button>
    </div>
    <template v-else-if="arranging">
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="findBoms">
        <label>{{ t("manufacturingFindBom") }}<input v-model="search" :class="input" maxlength="100" data-test="planning-bom-query"></label>
        <button :class="button" :disabled="busy">{{ t("manufacturingSearch") }}</button>
      </form>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="schedule">
        <label>{{ t("manufacturingBom") }}
          <select v-model="bom" :class="input" required data-test="planning-bom">
            <option value="">–</option>
            <option v-for="entry in choices" :key="entry.name" :value="entry.name">{{ entry.item_name }} · {{ entry.name }}</option>
          </select>
        </label>
        <label>{{ t("quantity") }}
          <input v-model="quantity" :class="input" type="text" inputmode="numeric" dir="ltr" required
            :aria-invalid="releaseQuantity === null" data-test="planning-quantity">
          <span v-if="releaseQuantity === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("manufacturingReleaseQuantity") }}</span>
        </label>
        <label>{{ t("manufacturingStart") }}<LocalDate v-model="planned" :class="input" type="datetime-local" required data-test="planning-time" /></label>
        <button :class="button" :disabled="busy || !bom || !planned || releaseQuantity === null" data-test="planning-release">{{ t("manufacturingRelease") }}</button>
      </form>
    </template>
    <p v-if="!planDenied && scheduled?.work_order" role="status">{{ t("manufacturingReleased") }} <span class="code">{{ scheduled.work_order }}</span></p>
    <ul v-if="!planDenied && scheduled?.shortages.length" role="status" class="space-y-1 text-amber-900 dark:text-amber-200">
      <li v-for="shortage in scheduled.shortages" :key="shortage.item_code">{{ t("orderMissing") }} · {{ shortage.item_code }} × {{ shortage.missing }}</li>
    </ul>
    <div v-if="releasedRefresh" class="space-y-2" data-test="planning-release-readback">
      <p v-if="!planDenied" role="status">{{ t("manufacturingPlanRefresh") }} <bdi v-if="!scheduled?.work_order">{{ releasedRefresh.work }}</bdi></p>
      <button type="button" :class="button" :disabled="busy" data-test="planning-reload-released" @click="retryReleased">{{ t("manufacturingReloadPlan") }}</button>
    </div>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <p v-if="!releasedRefresh && displayed" class="subtle" aria-live="polite" data-test="planning-applied-period">
      {{ t("manufacturingDisplayedPeriod") }}: <bdi dir="ltr">{{ displayed.start }} – {{ displayed.end }}</bdi>
    </p>
    <p v-if="!releasedRefresh && report && !report.work_orders.length">{{ t("manufacturingEmpty") }}</p>
    <template v-if="!releasedRefresh && capacityRows.length">
      <h4 class="font-medium">{{ t("manufacturingCapacity") }}</h4>
      <ul class="space-y-1 text-sm">
        <li v-for="slot in capacityRows" :key="slot.workstation + slot.date" data-test="planning-capacity-row">
          {{ slot.workstation }} · {{ displayDate(slot.date) }} · {{ t("manufacturingLoad", { planned: value(slot.scheduled_minutes), capacity: value(slot.capacity_minutes) }) }}
          <span v-if="slot.warning" class="ms-1 font-medium text-amber-800 dark:text-amber-200"
            data-test="planning-capacity-warning">{{ t(slot.warning) }}</span>
        </li>
      </ul>
    </template>
    <template v-if="!releasedRefresh && report?.work_orders.length">
      <label class="block">{{ t("manufacturingWorkFilter") }}
        <input v-model="workQuery" :class="input" type="search" maxlength="140" data-test="planning-work-filter">
      </label>
      <p v-if="!visibleWorkOrders.length" class="subtle" role="status" data-test="planning-work-filter-empty">{{ t("manufacturingWorkNoMatches") }}</p>
    </template>
    <ul v-if="!releasedRefresh && report && visibleWorkOrders.length" class="space-y-2">
      <li v-for="work in visibleWorkOrders" :key="work.work_order" class="rounded border border-slate-300 p-3 dark:border-slate-600">
        <button type="button" :class="button" :aria-expanded="selected === work.work_order" @click="selected = selected === work.work_order ? '' : work.work_order">
          <span class="code">{{ work.work_order }}</span> · {{ work.sku }} · {{ t("manufacturingProduced", { actual: value(work.produced_quantity), planned: value(work.quantity) }) }}
        </button>
        <div v-if="selected === work.work_order" class="mt-2 space-y-2 text-sm">
          <p v-if="work.planned_start">{{ t("manufacturingScheduled") }} {{ displayDate(work.planned_start) }}<template v-if="work.planned_end"> · {{ displayDate(work.planned_end) }}</template></p>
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
