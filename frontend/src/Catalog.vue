<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { api, ApiError, type Product, type ShelfRow, type Warehouse } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const products = ref<Product[]>([]);
const warehouses = ref<Warehouse[]>([]);
const shelves = ref<ShelfRow[]>([]);
const warehouseId = ref("");
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
const sku = ref("");
const name = ref("");
const barcode = ref("");
const shelfCode = ref("");
const shelfLabel = ref("");
const fieldError = ref("");

const input = "mt-1 block w-full min-h-11 rounded border border-slate-500 bg-white px-3 text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:bg-slate-800 dark:text-slate-100";
const button = "min-h-11 rounded px-3 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50";
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";

async function load() {
  try {
    const [p, w] = await Promise.all([api.catalog(props.companyId), api.warehouses(props.companyId)]);
    products.value = p.products;
    warehouses.value = w.warehouses;
    if (!warehouses.value.some((x) => x.warehouse_id === warehouseId.value)) warehouseId.value = warehouses.value[0]?.warehouse_id ?? "";
    shelves.value = warehouseId.value ? (await api.shelves(props.companyId, warehouseId.value)).locations : [];
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    loaded.value = true;
  }
}

async function run(action: () => Promise<unknown>) {
  busy.value = true;
  error.value = null;
  fieldError.value = "";
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
    fieldError.value = Object.keys((e as ApiError & { fields?: object }).fields ?? {})[0] ?? "";
  } finally {
    busy.value = false;
    await load();
  }
}

const addProduct = () =>
  run(async () => {
    await api.createProduct({ company_id: props.companyId, sku: sku.value, name: name.value, unit_code: "pcs", barcode: barcode.value.trim() || undefined });
    sku.value = name.value = barcode.value = "";
  });
const toggleProduct = (p: Product) => run(() => api.updateProduct({ company_id: props.companyId, product_id: p.product_id, active: p.active ? 0 : 1 }));
const addShelf = () =>
  run(async () => {
    await api.createShelf({ company_id: props.companyId, warehouse_id: warehouseId.value, location_code: shelfCode.value, label: shelfLabel.value.trim() || undefined });
    shelfCode.value = shelfLabel.value = "";
  });
const toggleShelf = (s: ShelfRow) => run(() => api.updateShelf({ company_id: props.companyId, location_id: s.location_id, active: s.active ? 0 : 1 }));
watch(warehouseId, async (id) => {
  if (loaded.value && id) shelves.value = (await api.shelves(props.companyId, id)).locations;
});
onMounted(load);
</script>

<template>
  <section class="space-y-6" data-test="catalog">
    <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="catalog-error">✕ {{ t("errors." + error.code) }}</div>

    <template v-if="loaded && products.length + warehouses.length">
      <div :class="card">
        <h2 class="mb-3 text-xl font-semibold">{{ t("catalogTitle") }}</h2>
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead><tr class="text-slate-700 dark:text-slate-300"><th class="text-start">SKU</th><th class="text-start">{{ t("productName") }}</th><th class="text-start">{{ t("memberStatus") }}</th><th></th></tr></thead>
            <tbody>
              <tr v-for="p in products" :key="p.product_id" class="border-t border-slate-200 dark:border-slate-700" data-test="product">
                <td class="py-2 pe-2"><span class="code">{{ p.sku }}</span></td>
                <td>{{ p.name }}</td>
                <td><span :class="p.active ? 'text-green-800 dark:text-green-300' : 'text-slate-700 dark:text-slate-300'">{{ p.active ? "✓ " + t("memberActive") : "– " + t("archived") }}</span></td>
                <td class="text-end"><button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="toggle-product" @click="toggleProduct(p)">{{ p.active ? t("archive") : t("restore") }}</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <form novalidate :class="[card, 'space-y-3']" @submit.prevent="addProduct">
        <h2 class="text-lg font-semibold">{{ t("productAdd") }}</h2>
        <label class="block"><span class="font-medium">SKU</span><input v-model="sku" autocomplete="off" :class="input" :aria-invalid="fieldError === 'sku'" data-test="product-sku" /></label>
        <label class="block"><span class="font-medium">{{ t("productName") }}</span><input v-model="name" autocomplete="off" :class="input" data-test="product-name" /></label>
        <label class="block"><span class="font-medium">{{ t("productBarcode") }}</span><input v-model="barcode" autocomplete="off" :class="input" data-test="product-barcode" /></label>
        <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy" data-test="product-add">{{ t("productAdd") }}</button>
      </form>

      <div :class="card">
        <h2 class="mb-3 text-lg font-semibold">{{ t("shelvesTitle") }}</h2>
        <label class="block"><span class="font-medium">{{ t("warehouse") }}</span>
          <select v-model="warehouseId" :class="input" data-test="warehouse"><option v-for="w in warehouses" :key="w.warehouse_id" :value="w.warehouse_id">{{ w.name }} ({{ w.locations }})</option></select>
        </label>
        <ul class="mt-3 space-y-2">
          <li v-for="s in shelves" :key="s.location_id" class="flex flex-wrap items-center gap-3 text-sm" data-test="shelf">
            <span class="code">{{ s.location_code }}</span>
            <span :class="s.active ? 'text-green-800 dark:text-green-300' : 'text-slate-700 dark:text-slate-300'">{{ s.active ? "✓ " + t("memberActive") : "– " + t("archived") }}</span>
            <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="toggle-shelf" @click="toggleShelf(s)">{{ s.active ? t("archive") : t("restore") }}</button>
          </li>
        </ul>
        <form novalidate class="mt-4 space-y-3" @submit.prevent="addShelf">
          <label class="block"><span class="font-medium">{{ t("shelfCode") }}</span><input v-model="shelfCode" autocomplete="off" :class="input" data-test="shelf-code" /></label>
          <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !warehouseId" data-test="shelf-add">{{ t("shelfAdd") }}</button>
        </form>
      </div>
    </template>
    <p v-else-if="loaded && error?.code === 'permission_denied'" data-test="catalog-denied">{{ t("noCatalogAccess") }}</p>
  </section>
</template>
