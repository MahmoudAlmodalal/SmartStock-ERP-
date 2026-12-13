<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api, type ApiError, type InventoryTrace, type Product } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; products: Product[]; input: string; button: string }>();
const products = computed(() => props.products.filter((item) => item.tracking && item.tracking !== "none"));
const productId = ref("");
const kind = ref<"serial" | "batch">("serial");
const identity = ref("");
const result = ref<InventoryTrace | null>(null);
const query = ref<{ productId: string; kind: string; identity: string } | null>(null);
const error = ref<ApiError | null>(null);
const busy = ref(false);
const identifier = computed(() => identity.value.trim());
let searchRevision = 0;
const selected = computed(() => products.value.find((product) => product.product_id === productId.value));

function chooseProduct() {
  kind.value = selected.value?.tracking === "batch" ? "batch" : "serial";
}

function clearSearch() {
  ++searchRevision;
  busy.value = false;
  error.value = null;
  result.value = null;
  query.value = null;
}
watch([productId, kind, identifier], clearSearch, { flush: "sync" });
onBeforeUnmount(() => { ++searchRevision; });

async function search(page?: number) {
  const criteria = page === undefined
    ? { productId: productId.value, kind: kind.value, identity: identifier.value } : query.value;
  if (!criteria?.productId || !criteria.identity || busy.value) return;
  const revision = ++searchRevision;
  if (page === undefined) {
    result.value = null;
    query.value = null;
  }
  busy.value = true;
  error.value = null;
  try {
    const response = await api.traceInventory(props.companyId, criteria.productId, criteria.kind, criteria.identity, page ?? 1);
    if (revision !== searchRevision) return;
    result.value = response;
    query.value = criteria;
  } catch (e) {
    if (revision === searchRevision) error.value = e as ApiError;
  } finally {
    if (revision === searchRevision) busy.value = false;
  }
}
</script>

<template>
  <section v-if="products.length" class="space-y-3" data-test="inventory-trace">
    <h2 class="text-lg font-semibold">{{ t("trackingTitle") }}</h2>
    <form class="grid gap-2 sm:grid-cols-2" @submit.prevent="search()">
      <label>{{ t("colSku") }}
        <select v-model="productId" :class="input" required @change="chooseProduct">
          <option value="">–</option>
          <option v-for="product in products" :key="product.product_id" :value="product.product_id">{{ product.sku }}</option>
        </select>
      </label>
      <label>{{ t("trackingMode") }}
        <select v-model="kind" :class="input">
          <option v-if="selected?.tracking !== 'batch'" value="serial">{{ t("trackingSerialNumber") }}</option>
          <option v-if="selected?.tracking !== 'serial'" value="batch">{{ t("trackingBatchNumber") }}</option>
        </select>
      </label>
      <label>{{ t(kind === "serial" ? "trackingSerialNumber" : "trackingBatchNumber") }}<input v-model="identity" :class="input" maxlength="80" required data-test="trace-identifier"></label>
      <button :class="[button, 'self-end bg-blue-700 text-white']" :disabled="busy">{{ t("trackingFind") }}</button>
    </form>
    <p v-if="busy" role="status">{{ t("loading") }}</p>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <template v-if="result">
      <p class="font-medium code" data-test="trace-result">{{ result.sku }} · {{ result.identifier }}</p>
      <p v-if="result.warranty_expiry">{{ t("trackingWarranty") }} {{ result.warranty_expiry }}</p>
      <p v-if="!result.movements.length">{{ t("trackingEmpty") }}</p>
      <ul class="space-y-2">
        <li v-for="move in result.movements" :key="move.movement_id" class="rounded border border-slate-300 p-2 text-sm dark:border-slate-600">
          <p>{{ move.posting_date }} · {{ move.warehouse }} · {{ move.quantity }}</p>
          <p>{{ t("trackingMovement." + move.voucher_type) === "trackingMovement." + move.voucher_type ? move.voucher_type : t("trackingMovement." + move.voucher_type) }} <span class="code">{{ move.voucher_no }}</span></p>
          <p v-if="move.invoices.length">{{ t("trackingInvoices") }} <span class="code">{{ move.invoices.join(", ") }}</span></p>
          <p v-if="move.work_order">{{ t("trackingWorkOrder") }} <span class="code">{{ move.work_order }}</span></p>
        </li>
      </ul>
      <div class="flex flex-wrap gap-2">
        <button v-if="result.page > 1" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="search(result.page - 1)">{{ t("reportPrevious") }}</button>
        <button v-if="result.has_more" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="search(result.page + 1)">{{ t("reportNext") }}</button>
      </div>
    </template>
  </section>
</template>
