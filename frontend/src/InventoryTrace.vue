<script setup lang="ts">
import LabelButton from "./LabelButton.vue";
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import { api, ApiError, type InventoryTrace, type Product } from "./api";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { displayDate, numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; products: Product[]; input: string; button: string }>();
const selected = shallowRef<SkuSelection | null>(null);
const productId = computed(() => selected.value?.product_id ?? "");
const kind = ref<"serial" | "batch">("serial");
const identity = ref("");
const result = ref<InventoryTrace | null>(null);
const query = ref<{ productId: string; kind: string; identity: string } | null>(null);
const error = ref<ApiError | null>(null);
const failedPage = ref<number | null>(null);
const restartRequired = ref(false);
const anchors = new Map<number, string>();
const busy = ref(false);
const identifier = computed(() => identity.value.trim());
const validIdentifier = (value: string) => /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/.test(value);
const invalidIdentifier = computed(() => !!identifier.value && !validIdentifier(identifier.value));
const canRetryLookup = computed(() => {
  const failure = error.value;
  return !!failure && !result.value && !!productId.value && validIdentifier(identifier.value) &&
    (failure.code === "network" || failure.status === 429 || failure.status >= 500) &&
    !["permission_denied", "authentication_required", "company_inactive"].includes(failure.code);
});
let searchRevision = 0;
watch(productId, () => {
  identity.value = "";
  kind.value = selected.value?.tracking === "batch" ? "batch" : "serial";
}, { flush: "sync" });
watch(kind, () => { identity.value = ""; }, { flush: "sync" });

function clearSearch() {
  ++searchRevision;
  busy.value = false;
  error.value = null;
  failedPage.value = null;
  restartRequired.value = false;
  anchors.clear();
  result.value = null;
  query.value = null;
}
watch([productId, kind, identifier], clearSearch, { flush: "sync" });
onBeforeUnmount(() => { ++searchRevision; });

async function search(page?: number) {
  const criteria = page === undefined
    ? { productId: productId.value, kind: kind.value, identity: identifier.value } : query.value;
  if (!criteria?.productId || !validIdentifier(criteria.identity) || busy.value) return;
  const revision = ++searchRevision;
  if (page === undefined) {
    result.value = null;
    query.value = null;
    anchors.clear();
  }
  const target = page ?? 1;
  const anchor = anchors.get(target);
  busy.value = true;
  error.value = null;
  failedPage.value = null;
  restartRequired.value = false;
  try {
    const args = [props.companyId, criteria.productId, criteria.kind, criteria.identity, target] as const;
    const response = await (anchor ? api.traceInventory(...args, anchor) : api.traceInventory(...args));
    if (revision !== searchRevision) return;
    if (response?.identifier !== criteria.identity || response.product_id !== criteria.productId || response.kind !== criteria.kind ||
      response.page !== target || !Array.isArray(response.movements)) {
      throw new ApiError("server", 502, "The trace reply did not match the requested label and page.");
    }
    for (const cachedPage of anchors.keys()) if (cachedPage > target) anchors.delete(cachedPage);
    if (response.next_after_movement) anchors.set(target + 1, response.next_after_movement);
    result.value = response;
    query.value = criteria;
  } catch (e) {
    if (revision === searchRevision) {
      const failure = e instanceof ApiError ? e : new ApiError("unknown", 0, "");
      const accessDenied = failure.status === 401 || failure.status === 403
        || ["authentication_required", "permission_denied", "company_inactive"].includes(failure.code);
      if (accessDenied) {
        // A refused page also invalidates previously visible figures and cursor history.
        clearSearch();
        error.value = failure;
        return;
      }
      error.value = failure;
      if (anchor && failure.code === "validation_error" && failure.fields?.after_movement) {
        restartRequired.value = true;
      } else if (page !== undefined && result.value) failedPage.value = page;
    }
  } finally {
    if (revision === searchRevision) busy.value = false;
  }
}
</script>

<template>
  <section class="space-y-3" data-test="inventory-trace">
    <h2 class="text-lg font-semibold">{{ t("trackingTitle") }}</h2>
    <form class="grid gap-2 sm:grid-cols-2" @submit.prevent="search()">
      <div class="space-y-2 sm:col-span-2">
        <ActiveSkuPicker v-model="selected" :company-id="companyId" :products="products"
          :input-class="input" :button-class="button" search-test="trace" select-test="trace-product" required tracked />
      </div>
      <label>{{ t("trackingMode") }}
        <select v-model="kind" :class="input" data-test="trace-kind">
          <option v-if="selected?.tracking !== 'batch'" value="serial">{{ t("trackingSerialNumber") }}</option>
          <option v-if="selected?.tracking !== 'serial'" value="batch">{{ t("trackingBatchNumber") }}</option>
        </select>
      </label>
      <label>{{ t(kind === "serial" ? "trackingSerialNumber" : "trackingBatchNumber") }}
        <input v-model="identity" :class="input" maxlength="80" required data-test="trace-identifier"
          :aria-invalid="invalidIdentifier || undefined" :aria-describedby="invalidIdentifier ? 'trace-label-format' : undefined">
      </label>
      <p v-if="invalidIdentifier" id="trace-label-format" class="sm:col-span-2 text-sm" role="status">{{ t("trackingLabelFormat") }}</p>
      <button :class="[button, 'self-end bg-blue-700 text-white']" :disabled="busy || invalidIdentifier">{{ t("trackingFind") }}</button>
    </form>
    <p v-if="busy" role="status">{{ t("loading") }}</p>
    <div v-if="error" class="space-y-2">
      <p role="alert" class="text-red-800 dark:text-red-300">{{ t(restartRequired ? "trackingBoundaryChanged" : "errors." + error.code) }}</p>
      <button v-if="restartRequired" type="button" :class="button" data-test="trace-restart"
        @click="search()">{{ t("trackingRestart") }}</button>
      <button v-else-if="failedPage !== null" type="button" :class="button" data-test="trace-retry-page"
        @click="search(failedPage)">{{ t("retry") }}</button>
      <button v-else-if="canRetryLookup" type="button" :class="button" data-test="trace-retry-lookup"
        @click="search()">{{ t("retry") }}</button>
    </div>
    <p role="status" aria-atomic="true" data-test="trace-confirmed-page" :class="result ? 'text-sm font-medium' : 'sr-only'">
      {{ result ? t("trackingMovementPage", { page: numberFormat.format(result.page) }) : "" }}
    </p>
    <template v-if="result">
      <p class="font-medium code" data-test="trace-result">{{ result.sku }} · {{ result.identifier }}</p>
      <LabelButton v-if="query?.kind === 'serial'" :title="result.sku" :value="result.identifier" />
      <p v-if="result.warranty_expiry">{{ t("trackingWarranty") }} {{ result.warranty_expiry }}</p>
      <section v-if="query?.kind === 'serial' && result.original_assembly" class="space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
        data-test="trace-original-assembly" aria-labelledby="trace-original-heading">
        <h3 id="trace-original-heading" class="font-semibold">{{ t("trackingOriginalAssembly") }}</h3>
        <p class="text-sm">{{ t("trackingOriginalNote") }}</p>
        <dl class="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
          <dt>{{ t("trackingWorkOrder") }}</dt><dd><bdi class="code break-all">{{ result.original_assembly.work_order }}</bdi></dd>
          <dt>{{ t("trackingManufactureEntry") }}</dt><dd><bdi class="code break-all">{{ result.original_assembly.stock_entry }}</bdi></dd>
        </dl>
        <ul class="space-y-2">
          <li v-for="(component, index) in result.original_assembly.components" :key="index" class="border-s border-slate-400 ps-3 text-sm"
            data-test="trace-original-component">
            <p><bdi class="code break-all">{{ component.item_code }}</bdi> × <bdi>{{ component.quantity }}</bdi></p>
            <p><bdi>{{ component.warehouse }}</bdi></p>
            <p v-if="component.serial_numbers.length">{{ t("trackingSerialNumber") }}: <bdi class="code break-all">{{ component.serial_numbers.join(", ") }}</bdi></p>
            <p v-if="component.batch_numbers.length">{{ t("trackingBatchNumber") }}: <bdi class="code break-all">{{ component.batch_numbers.join(", ") }}</bdi></p>
            <p v-if="!component.serial_numbers.length && !component.batch_numbers.length">{{ t("trackingOriginalNoIdentities") }}</p>
          </li>
        </ul>
      </section>
      <section v-if="query?.kind === 'serial' && result.latest_component_check"
        class="space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
        data-test="trace-component-check" aria-labelledby="trace-component-check-heading">
        <h3 id="trace-component-check-heading" class="font-semibold">{{ t("trackingLatestComponentCheck") }}</h3>
        <p class="text-sm">{{ t("trackingComponentCheckLimit") }}</p>
        <p class="text-sm">
          {{ t("trackingComponentCheckedAt") }} <bdi>{{ displayDate(result.latest_component_check.checked_at) }}</bdi> ·
          {{ t("trackingInstallationVisit") }} <bdi class="code break-all">{{ result.latest_component_check.display_code }}</bdi>
        </p>
        <dl class="grid gap-2 sm:grid-cols-[auto_1fr] text-sm">
          <template v-for="row in result.latest_component_check.observed_slots" :key="row.slot">
            <dt class="font-medium" data-test="trace-observed-slot"><bdi>{{ row.slot }}</bdi></dt>
            <dd><bdi class="code break-all">{{ row.sku ?? row.product_id }}</bdi> ·
              {{ t("trackingSerialNumber") }}: <bdi class="code break-all">{{ row.part_serial }}</bdi></dd>
          </template>
        </dl>
      </section>
      <p v-else-if="query?.kind === 'serial' && result.original_assembly && result.latest_component_check === null"
        class="text-sm" data-test="trace-no-component-check">{{ t("trackingComponentCheckNone") }}</p>
      <section v-if="query?.kind === 'serial' && result.repair_history?.visits.length"
        class="space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
        data-test="trace-device-repairs" aria-labelledby="trace-repairs-heading">
        <h3 id="trace-repairs-heading" class="font-semibold">{{ t("trackingRepairHistory") }}</h3>
        <p class="text-sm">{{ t("trackingRepairHistoryNote") }}</p>
        <ul class="space-y-1 text-sm">
          <li v-for="visit in result.repair_history.visits" :key="visit.repair_id" data-test="trace-device-repair">
            <time :datetime="visit.received_date">{{ displayDate(visit.received_date) }}</time> ·
            {{ t("repairStatus." + visit.status) }} · <bdi class="code break-all">{{ visit.display_code }}</bdi>
          </li>
        </ul>
        <p v-if="result.repair_history.has_more" class="text-sm">{{ t("trackingRepairHistoryMore") }}</p>
      </section>
      <section v-if="query?.kind === 'serial' && result.installation_history?.checks.length"
        class="space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
        data-test="trace-device-installations" aria-labelledby="trace-installations-heading">
        <h3 id="trace-installations-heading" class="font-semibold">{{ t("trackingInstallationHistory") }}</h3>
        <p class="text-sm">{{ t("trackingInstallationHistoryNote") }}</p>
        <ul class="space-y-2 text-sm">
          <li v-for="record in result.installation_history.checks" :key="record.installation_id"
            data-test="trace-device-installation" class="border-s border-slate-400 ps-3">
            <p><time :datetime="record.recorded_date">{{ displayDate(record.recorded_date) }}</time> · <bdi class="code">{{ record.part_serial }}</bdi></p>
            <p>{{ t("trackingInstallationVisit") }} <bdi class="code break-all">{{ record.display_code }}</bdi></p>
            <p>{{ t("trackingInstallationIssue") }} <bdi class="code break-all">{{ record.stock_entry }}</bdi></p>
            <p v-if="record.stock_issue_state !== 'posted'" class="text-amber-900 dark:text-amber-200">
              {{ t("repairStockIssue." + record.stock_issue_state) }}
            </p>
          </li>
        </ul>
        <p v-if="result.installation_history.has_more" class="text-sm">{{ t("trackingRepairHistoryMore") }}</p>
      </section>
      <p v-if="!result.movements.length">{{ t("trackingEmpty") }}</p>
      <p v-if="result.movements.some(move => !!move.posting_datetime)" class="text-sm">{{ t("trackingSiteTime") }}</p>
      <ul class="space-y-2">
        <li v-for="move in result.movements" :key="move.movement_id" class="rounded border border-slate-300 p-2 text-sm dark:border-slate-600">
          <p><bdi><time :datetime="move.posting_datetime ?? move.posting_date">{{
            move.posting_datetime?.replace("T", " ") ?? move.posting_date
          }}</time></bdi> · <bdi>{{ move.warehouse }}</bdi> · <bdi>{{ move.quantity }}</bdi></p>
          <p>{{ t("trackingMovement." + move.voucher_type) === "trackingMovement." + move.voucher_type ? move.voucher_type : t("trackingMovement." + move.voucher_type) }} <span class="code">{{ move.voucher_no }}</span></p>
          <p v-if="move.invoices.length">{{ t("trackingInvoices") }} <span class="code">{{ move.invoices.join(", ") }}</span></p>
          <p v-if="move.work_order">{{ t("trackingWorkOrder") }} <span class="code">{{ move.work_order }}</span></p>
        </li>
      </ul>
      <div v-if="!restartRequired" class="flex flex-wrap gap-2">
        <button data-test="trace-prev" v-if="result.page > 1" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="search(result.page - 1)">{{ t("reportPrevious") }}</button>
        <button data-test="trace-next" v-if="result.has_more && result.next_after_movement !== null" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="search(result.page + 1)">{{ t("reportNext") }}</button>
      </div>
    </template>
  </section>
</template>
