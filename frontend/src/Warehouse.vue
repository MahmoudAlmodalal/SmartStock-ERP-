<script setup lang="ts">
import LabelButton from "./LabelButton.vue";
import PutawayOperator from "./PutawayOperator.vue";
import SupplierRmas from "./SupplierRmas.vue";
import Pager from "./Pager.vue";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, isStockQuantity, type ShelfContents } from "./api";
import { locale, numberFormat, unitLabel, t } from "./i18n";
import { formatRoute } from "./route";

const props = defineProps<{ companyId: string; warehouse?: string; initial?: string; shelf?: string;
  putawayWarehouses?: string[]; actor?: string }>();
const warehouseLink = computed(() => formatRoute({ companyId: props.companyId, view: "warehouse" }) +
  (props.warehouse ? "?" + new URLSearchParams({ warehouse: props.warehouse }) : ""));
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const data = ref<ShelfContents | null>(null);
const transfer = ref("");
const transferred = { en: "Transfer confirmed", de: "Umlagerung bestätigt", ar: "تم تأكيد النقل" };
function moved(voucher: string) {
  transfer.value = voucher;
  refresh();
}
watch(() => [props.actor, props.companyId], () => { transfer.value = ""; });
const search = ref(props.initial ?? "");
const searchInput = ref<HTMLInputElement>();
const filtered = computed(() => search.value.trim().length > 0);
function clearSearch() {
  search.value = "";
  searchInput.value?.focus();
}
const resultsHeading = ref<HTMLElement>();
const errorNotice = ref<HTMLElement>();
const error = ref<ApiError | null>(null);
const loaded = ref(false);
const canRetry = computed(() => {
  const failure = error.value;
  return !!failure && (failure.code === "network" || failure.status === 429 || failure.status >= 500);
});
let requestedPage = 1;
let timer: ReturnType<typeof setTimeout> | undefined;
let revision = 0;

function submitSearch() {
  // A scanner or keyboard Enter can commit a queued search immediately.
  if (timer === undefined) return;
  clearTimeout(timer);
  timer = undefined;
  void load();
}


function validTotals(value: ShelfContents["totals"] | ShelfContents["shelves"][number]["totals"] | undefined): boolean {
  return !!value && [value.on_hand, value.reserved, value.available].every(isStockQuantity);
}

function validItems(items: ShelfContents["shelves"][number]["items"]): boolean {
  return Array.isArray(items) && items.every(item => !!item &&
    [item.quantity, item.reserved_quantity, item.available_quantity].every(isStockQuantity));
}

function verifyPage(result: ShelfContents, expectedPage: number, warehouse?: string, shelf?: string) {
  if (result?.page !== expectedPage || !Number.isSafeInteger(result.page_size) || result.page_size < 1 ||
    !Number.isSafeInteger(result.total) || result.total < 0 || !Array.isArray(result.shelves) ||
    !validTotals(result.totals) || !Number.isSafeInteger(result.totals.shelves) || result.totals.shelves < 0 ||
    (result.totals.unavailable !== undefined && !isStockQuantity(result.totals.unavailable)) ||
    result.shelves.some(row => !row || !validTotals(row.totals) || !validItems(row.items)) ||
    (result.staging !== null && (!result.staging || !validTotals(result.staging.totals) || !validItems(result.staging.items))) ||
    (warehouse && (result.staging || result.shelves.some(row => row.warehouse_id !== warehouse))) ||
    (shelf && (result.staging || result.total > 1 || result.shelves.length > 1 ||
      result.shelves.some(row => row.location_id !== shelf)))) {
    throw new ApiError("server", 502, "Warehouse shelves or quantities did not match the requested stock view.");
  }
}

async function load(page=1, returnFocus=false) {
  const priorFocus = returnFocus ? document.activeElement : null;
  const request = ++revision;
  requestedPage = page;
  loaded.value = false;
  error.value = null;
  try {
    const company = props.companyId;
    const warehouse = props.warehouse;
    const shelf = props.shelf;
    const query = search.value.trim() || undefined;
    const read = (pageNumber: number) => shelf
      ? api.shelfContents(company, query, pageNumber, warehouse, shelf)
      : api.shelfContents(company, query, pageNumber, warehouse);
    const result = await read(page);
    if (request !== revision) return;
    verifyPage(result, page, warehouse, shelf);
    const lastPage = Math.max(1, Math.ceil(result.total / result.page_size));
    if (!result.shelves.length && Number.isFinite(lastPage) && lastPage < page) {
      requestedPage = lastPage;
      const last = await read(lastPage);
      if (request === revision) {
        verifyPage(last, lastPage, warehouse, shelf);
        data.value = last;
      }
    } else {
      data.value = result;
    }
  } catch (e) {
    if (request === revision) {
      const failure = e instanceof ApiError ? e : new ApiError("unknown", 0, "");
      error.value = failure;
      if (failure.code === "authentication_required") emit("session-changed", failure);
    }
  } finally {
    if (request === revision) {
      loaded.value = true;
      if (priorFocus) {
        await nextTick();
        // Do not interrupt a new search or steal focus from another control.
        if (request === revision && (document.activeElement === priorFocus || document.activeElement === document.body)) {
          (error.value ? errorNotice.value : resultsHeading.value)?.focus();
        }
      }
    }
  }
}
function changePage(page: number) {
  void load(page, true);
}
function retry() {
  if (canRetry.value) void load(requestedPage);
}
function refresh() {
  if (loaded.value && !error.value && data.value) void load(data.value.page);
}
onMounted(() => load());
onBeforeUnmount(() => {
  revision++;
  clearTimeout(timer);
});

watch(search, () => {
  // Invalidate an in-flight response immediately, not after the debounce.
  revision++;
  clearTimeout(timer);
  loaded.value = false;
  error.value = null;
  timer = setTimeout(() => { timer = undefined; void load(); }, 250);
}, { flush: "sync" });

const num = (q: string) => numberFormat.value.format(Number(q));
const card = "panel";
const input = "field";
</script>

<template>
  <section class="space-y-6" data-test="warehouse">
    <div :class="card">
      <h2 class="text-lg font-semibold">{{ t("warehouseTitle") }}</h2>
      <p v-if="transfer" class="mt-2" role="status">{{ transferred[locale] }} · <bdi>{{ transfer }}</bdi></p>
      <p class="mt-1 text-sm text-slate-600 dark:text-slate-300">{{ t("warehouseIntro") }}</p>
      <div v-if="shelf" class="mt-3 flex flex-wrap items-center gap-2">
        <span class="text-sm">{{ t("warehouseOpenedShelf") }}</span>
        <a :href="warehouseLink" class="action" data-test="warehouse-all-shelves">{{ t("warehouseAllShelves") }}</a>
      </div>
      <form data-test="warehouse-search-form" @submit.prevent="submitSearch">
        <label class="mt-3 block text-sm font-medium">
          {{ t("warehouseSearch") }}
          <input ref="searchInput" v-model="search" :class="input" type="search" data-test="warehouse-search" @keydown.enter.prevent="submitSearch" />
        </label>
      </form>
      <button type="button" class="action mt-2" :disabled="!loaded || !!error || !data"
        data-test="warehouse-refresh-stock" @click="refresh">{{ t("warehouseRefreshStock") }}</button>

      <div v-if="error" class="mt-3 rounded border border-red-600 bg-red-50 p-3 text-red-900">
        <p ref="errorNotice" role="alert" tabindex="-1" data-test="warehouse-denied">✕ {{ t("errors." + error.code) }}</p>
        <button v-if="canRetry" type="button" class="action mt-2" data-test="warehouse-retry" @click="retry">{{ t("retry") }}</button>
      </div>
      <p v-else-if="!loaded" role="status" class="mt-3 text-sm">{{ t("loading") }}</p>
      <template v-else-if="data">
        <h3 ref="resultsHeading" tabindex="-1" class="mt-4 font-semibold" data-test="warehouse-results-heading">
          {{ t("warehouseResultsHeading") }}
        </h3>
        <nav v-if="data.total > data.page_size || data.page > 1" :aria-label="t('warehousePageTop')" data-test="warehouse-page-top">
          <Pager :total="data.total" :page="data.page" :page-size="data.page_size" @change="changePage"/>
        </nav>
        <div v-if="filtered" class="mt-3 flex flex-wrap items-center gap-2">
          <p role="status" data-test="warehouse-filtered-totals">{{ t("warehouseFilteredTotals") }}</p>
          <button type="button" class="action" data-test="warehouse-clear-search" @click="clearSearch">
            {{ t("warehouseClearSearch") }}
          </button>
        </div>
        <dl class="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4" data-test="warehouse-stats">
          <div>
            <dt class="text-slate-600 dark:text-slate-300">{{ t("statShelves") }}</dt>
            <dd class="num text-xl font-semibold" data-test="warehouse-total-shelves">{{ data.totals.shelves }}</dd>
          </div>
          <div>
            <dt class="text-slate-600 dark:text-slate-300">{{ t("statOnHand") }}</dt>
            <dd class="num text-xl font-semibold" data-test="warehouse-total-on-hand">{{ num(data.totals.on_hand) }}</dd>
          </div>
          <div>
            <dt class="text-slate-600 dark:text-slate-300">{{ t("statReserved") }}</dt>
            <dd class="num text-xl font-semibold" data-test="warehouse-total-reserved">{{ num(data.totals.reserved) }}</dd>
          </div>
          <div>
            <dt class="text-slate-600 dark:text-slate-300">{{ t("statAvailable") }}</dt>
            <dd class="num text-xl font-semibold" data-test="warehouse-total-available">{{ num(data.totals.available) }}</dd>
          </div>
          <div v-if="data.totals.unavailable && Number(data.totals.unavailable) > 0">
            <dt class="text-slate-600 dark:text-slate-300">{{ t("statQuarantine") }}</dt>
            <dd class="num text-xl font-semibold" data-test="warehouse-total-quarantine">{{ num(data.totals.unavailable) }}</dd>
          </div>
        </dl>

        <SupplierRmas v-if="data.supplier_rmas?.length" :company-id="companyId" :rows="data.supplier_rmas" @refresh="load(data.page)" />

        <section v-if="data.staging && data.staging.items.length" class="mt-4 rounded border border-amber-400 bg-amber-50 p-3 dark:border-amber-700 dark:bg-amber-950/40" data-test="warehouse-staging">
          <header class="flex flex-wrap items-center gap-2">
            <h3 class="font-semibold">{{ t("stagingTitle") }}</h3>
            <span class="text-sm">{{ t("stagingHelp") }}</span>
            <span class="ms-auto text-sm">{{ t("statOnHand") }} <span class="num font-semibold" data-test="warehouse-staging-on-hand">{{ num(data.staging.totals.on_hand) }}</span></span>
          </header>
          <ul class="mt-2 space-y-1 text-sm">
            <li v-for="i in data.staging.items" :key="i.product_id ?? i.sku" class="flex flex-wrap items-center gap-2" data-test="warehouse-staging-item">
              <span class="code whitespace-nowrap">{{ i.sku }}</span>
              <span>{{ i.name }}</span>
              <span class="num ms-auto font-semibold">{{ num(i.quantity) }} {{ unitLabel(i.unit_code) }}</span>
            </li>
          </ul>
        </section>

        <p v-if="!data.shelves.length" class="mt-4 text-sm" data-test="warehouse-empty">{{ t("warehouseEmpty") }}</p>

        <div class="mt-4 space-y-4">
          <article v-for="s in data.shelves" :key="s.location_id" class="rounded border border-slate-300 dark:border-slate-700" data-test="warehouse-shelf">
            <header class="flex flex-wrap items-center gap-2 border-b border-slate-200 px-3 py-2 dark:border-slate-700">
              <span class="code rounded bg-slate-100 px-2 py-0.5 font-mono text-sm dark:bg-slate-700" data-test="warehouse-shelf-code">{{ s.location_code }}</span>
              <span class="text-sm">{{ s.warehouse_name }}<template v-if="s.label"> · {{ s.label }}</template></span>
              <LabelButton :title="s.warehouse_name" :value="s.location_code" />
              <span v-if="!s.active" class="rounded bg-amber-100 px-2 text-xs text-amber-900">{{ t("archived") }}</span>
              <span class="ms-auto flex flex-wrap gap-x-3 gap-y-1 px-1 text-sm" data-test="shelf-summary">
                <span class="whitespace-nowrap">{{ t("statOnHand") }} <bdi class="num font-semibold" data-test="warehouse-shelf-on-hand">{{ num(s.totals.on_hand) }}</bdi></span>
                <span class="whitespace-nowrap">{{ t("statReserved") }} <bdi class="num">{{ num(s.totals.reserved) }}</bdi></span>
                <span class="whitespace-nowrap">{{ t("statAvailable") }} <bdi class="num">{{ num(s.totals.available) }}</bdi></span>
              </span>
            </header>
            <PutawayOperator v-if="actor && s.active && putawayWarehouses?.includes(s.warehouse_id)"
              :key="JSON.stringify([actor, companyId, s.warehouse_id, s.location_id])" :actor="actor"
              :company-id="companyId" :warehouse-id="s.warehouse_id" :location-id="s.location_id" :code="s.location_code"
              @moved="moved" @session-changed="emit('session-changed', $event)" />
            <p v-if="!s.items.length" class="px-3 py-2 text-sm text-slate-600 dark:text-slate-300">{{ t("warehouseShelfEmpty") }}</p>
            <ul v-else class="divide-y divide-slate-200 sm:hidden dark:divide-slate-700">
              <li v-for="i in s.items" :key="i.product_id ?? i.sku" class="space-y-2 p-3 text-sm" data-test="shelf-product">
                <div class="flex flex-wrap items-baseline gap-x-3">
                  <bdi dir="ltr" class="code max-w-full overflow-x-auto whitespace-nowrap">{{ i.sku }}</bdi>
                  <strong>{{ i.name }}</strong>
                  <span class="subtle">{{ unitLabel(i.unit_code) }}</span>
                </div>
                <dl class="shelf-quantities">
                  <div><dt>{{ t("statAvailable") }}</dt><dd>{{ num(i.available_quantity) }}</dd></div>
                  <div><dt>{{ t("statReserved") }}</dt><dd>{{ num(i.reserved_quantity) }}</dd></div>
                  <div><dt>{{ t("statOnHand") }}</dt><dd>{{ num(i.quantity) }}</dd></div>
                </dl>
              </li>
            </ul>
            <div v-if="s.items.length" class="hidden overflow-x-auto sm:block">
              <table class="w-full text-sm">
                <thead>
                  <tr>
                    <th class="px-3 py-1 text-start font-medium">{{ t("colSku") }}</th>
                    <th class="px-3 py-1 text-start font-medium">{{ t("productName") }}</th>
                    <th class="px-3 py-1 text-start font-medium">{{ t("unit") }}</th>
                    <th class="px-3 py-1 text-end font-medium">{{ t("colQty") }}</th>
                    <th class="px-3 py-1 text-end font-medium">{{ t("statReserved") }}</th>
                    <th class="px-3 py-1 text-end font-medium">{{ t("statAvailable") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="i in s.items" :key="i.product_id ?? i.sku" class="border-t border-slate-200 dark:border-slate-700" data-test="warehouse-item">
                    <td class="px-3 py-1"><span class="code whitespace-nowrap">{{ i.sku }}</span></td>
                    <td class="px-3 py-1">{{ i.name }}</td>
                    <td class="px-3 py-1">{{ unitLabel(i.unit_code) }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.quantity) }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.reserved_quantity) }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.available_quantity) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </article>
        </div>
        <nav v-if="data.total > data.page_size || data.page > 1" :aria-label="t('warehousePageBottom')" data-test="warehouse-page-bottom">
          <Pager :total="data.total" :page="data.page" :page-size="data.page_size" @change="changePage"/>
        </nav>
      </template>
    </div>
  </section>
</template>

<style scoped>
.shelf-quantities { display:flex; gap:.4rem; flex-wrap:wrap; font-size:.8rem; }
.shelf-quantities div { display:flex; gap:.35rem; padding:.25rem .5rem; background:var(--canvas); border-radius:.5rem; white-space:nowrap; }
.shelf-quantities div:first-child { background:var(--tint); color:var(--accent); }
.shelf-quantities dd { font-weight:700; }
</style>
