<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type ShelfContents } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const data = ref<ShelfContents | null>(null);
const search = ref("");
const error = ref<ApiError | null>(null);
const loaded = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let revision = 0;

async function load(request: number, query?: string) {
  try {
    const shelves = await api.shelfContents(props.companyId, query);
    if (request === revision) data.value = shelves;
  } catch (e) {
    if (request === revision) error.value = e as ApiError;
  } finally {
    if (request === revision) loaded.value = true;
  }
}
onMounted(() => load(++revision));
onBeforeUnmount(() => {
  revision++;
  clearTimeout(timer);
});

watch(search, (query) => {
  // Invalidate an in-flight response immediately, not after the debounce.
  const request = ++revision;
  clearTimeout(timer);
  loaded.value = false;
  error.value = null;
  timer = setTimeout(() => load(request, query.trim() || undefined), 250);
}, { flush: "sync" });

const num = (q: string) => numberFormat.value.format(Number(q));
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";
const input = "mt-1 block w-full min-h-11 rounded border border-slate-400 bg-white px-3 text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:bg-slate-800 dark:text-slate-100";
</script>

<template>
  <section class="space-y-6" data-test="warehouse">
    <div :class="card">
      <h2 class="text-lg font-semibold">{{ t("warehouseTitle") }}</h2>
      <p class="mt-1 text-sm text-slate-600 dark:text-slate-300">{{ t("warehouseIntro") }}</p>
      <label class="mt-3 block text-sm font-medium">
        {{ t("warehouseSearch") }}
        <input v-model="search" :class="input" type="search" data-test="warehouse-search" />
      </label>

      <p v-if="error" role="alert" class="mt-3 rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="warehouse-denied">
        ✕ {{ t("errors." + error.code) }}
      </p>
      <p v-else-if="!loaded" role="status" class="mt-3 text-sm">{{ t("loading") }}</p>
      <template v-else-if="data">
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

        <p v-if="!data.shelves.length" class="mt-4 text-sm" data-test="warehouse-empty">{{ t("warehouseEmpty") }}</p>

        <div class="mt-4 space-y-4">
          <article v-for="s in data.shelves" :key="s.location_id" class="rounded border border-slate-300 dark:border-slate-700" data-test="warehouse-shelf">
            <header class="flex flex-wrap items-center gap-2 border-b border-slate-200 px-3 py-2 dark:border-slate-700">
              <span class="code rounded bg-slate-100 px-2 py-0.5 font-mono text-sm dark:bg-slate-700" data-test="warehouse-shelf-code">{{ s.location_code }}</span>
              <span class="text-sm">{{ s.warehouse_name }}<template v-if="s.label"> · {{ s.label }}</template></span>
              <span v-if="!s.active" class="rounded bg-amber-100 px-2 text-xs text-amber-900">{{ t("archived") }}</span>
              <span class="ms-auto text-sm">
                {{ t("statOnHand") }} <span class="num font-semibold" data-test="warehouse-shelf-on-hand">{{ num(s.totals.on_hand) }}</span> ·
                {{ t("statReserved") }} <span class="num">{{ num(s.totals.reserved) }}</span> ·
                {{ t("statAvailable") }} <span class="num">{{ num(s.totals.available) }}</span>
              </span>
            </header>
            <p v-if="!s.items.length" class="px-3 py-2 text-sm text-slate-600 dark:text-slate-300">{{ t("warehouseShelfEmpty") }}</p>
            <div v-else class="overflow-x-auto">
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
                    <td class="px-3 py-1"><span class="code">{{ i.sku }}</span></td>
                    <td class="px-3 py-1">{{ i.name }}</td>
                    <td class="px-3 py-1">{{ i.unit_code }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.quantity) }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.reserved_quantity) }}</td>
                    <td class="num px-3 py-1 text-end">{{ num(i.available_quantity) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </article>
        </div>
      </template>
    </div>
  </section>
</template>
