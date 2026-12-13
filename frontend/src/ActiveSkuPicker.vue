<script lang="ts">
import type { Product } from "./api";

export type SkuSelection = Pick<Product, "product_id" | "sku"> & Partial<Pick<Product, "name">>;
</script>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api } from "./api";
import { t } from "./i18n";

const props = defineProps<{
  companyId: string;
  products: Product[];
  searchTest: string;
  selectTest: string;
  required?: boolean;
  inputClass: string;
  buttonClass: string;
}>();
const selected = defineModel<SkuSelection | null>({ required: true });
const search = ref("");
const query = computed(() => search.value.trim());
const matches = ref<Product[]>([]);
const total = ref(0);
const loading = ref(false);
const failed = ref(false);

const choices = computed(() => {
  const rows = query.value ? matches.value : props.products.filter(product => product.active);
  const picked = selected.value;
  return picked && !rows.some(row => row.product_id === picked.product_id) ? [picked, ...rows] : rows;
});
const selectedId = computed({
  get: () => selected.value?.product_id ?? "",
  set: id => { selected.value = choices.value.find(product => product.product_id === id) ?? null; },
});

let revision = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
function searchSku(debounce: boolean) {
  const currentQuery = query.value;
  const request = ++revision;
  clearTimeout(timer);
  matches.value = [];
  total.value = 0;
  failed.value = false;
  loading.value = !!currentQuery;
  if (!currentQuery) return;
  const run = async () => {
    try {
      const result = await api.catalog(props.companyId, currentQuery, 1);
      if (request !== revision) return;
      matches.value = result.products.filter(product => product.active);
      total.value = result.total;
    } catch {
      if (request === revision) failed.value = true;
    } finally {
      if (request === revision) loading.value = false;
    }
  };
  if (debounce) timer = setTimeout(run, 250);
  else void run();
}
watch(query, () => searchSku(true), { flush: "sync" });
onBeforeUnmount(() => { ++revision; clearTimeout(timer); });
</script>

<template>
  <label class="block"><span class="font-medium">{{ t("activeSkuSearch") }}</span>
    <input v-model="search" :class="inputClass" type="search" maxlength="64" autocomplete="off"
      :data-test="searchTest + '-sku-search'" @keydown.enter.prevent="searchSku(false)" />
  </label>
  <p v-if="loading" class="text-sm" role="status">{{ t("loading") }}</p>
  <div v-else-if="failed" class="text-sm">
    <p role="alert">{{ t("activeSkuSearchFailed") }}</p>
    <button type="button" :class="[buttonClass, 'border border-slate-500']"
      :data-test="searchTest + '-search-retry'" @click="searchSku(false)">{{ t("retry") }}</button>
  </div>
  <p v-else-if="query && !matches.length" class="text-sm" role="status"
    :data-test="searchTest + '-search-empty'">{{ t("catalogSearchEmpty") }}</p>
  <p v-else-if="total > matches.length" class="text-sm">{{ t("catalogSearchRefine") }}</p>
  <label class="block"><span class="font-medium">{{ t("product") }}</span>
    <select v-model="selectedId" :class="inputClass" :data-test="selectTest" :required="required">
      <option value="">–</option>
      <option v-for="p in choices" :key="p.product_id" :value="p.product_id">{{ p.sku }}<template v-if="p.name"> · {{ p.name }}</template></option>
    </select>
  </label>
</template>
