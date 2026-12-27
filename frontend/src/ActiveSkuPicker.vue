<script lang="ts">
import type { Product } from "./api";

export type SkuSelection = Pick<Product, "product_id" | "sku"> & Partial<Pick<Product, "name" | "tracking" | "unit_code">>;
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
  disabled?: boolean;
  invalid?: boolean;
  describedBy?: string;
  placeholder?: string;
  tracked?: boolean;
  ordinaryPieces?: boolean;
  selectExactBarcode?: boolean;
  excludedIds?: string[];
  inputClass: string;
  buttonClass: string;
}>();
const selected = defineModel<SkuSelection | null>({ required: true });
const emit = defineEmits<{ barcodeSelected: []; barcodeRejected: []; barcodePending: [pending: boolean] }>();
const search = ref("");
const query = computed(() => search.value.trim());
const matches = ref<Product[]>([]);
const truncated = ref(false);
const loading = ref(false);
const failed = ref(false);
const barcodeUnmatched = ref(false);
const scannedSku = ref("");
const checkingBarcode = ref(false);
const retryBarcode = ref(false);

const eligible = (product: Product) => props.tracked
  ? !!product.tracking && product.tracking !== "none" : product.active && (!props.ordinaryPieces || ((product.tracking ?? "none") === "none" && product.unit_code === "pcs"));
const isExcluded = (id: string) => props.excludedIds?.includes(id) === true;
const candidates = computed(() => (query.value ? matches.value : props.products.filter(eligible))
  .filter(row => !isExcluded(row.product_id)));
const choices = computed(() => {
  const rows = candidates.value;
  const picked = selected.value;
  return picked && !isExcluded(picked.product_id) && !rows.some(row => row.product_id === picked.product_id) ? [picked, ...rows] : rows;
});
const selectedId = computed({
  get: () => selected.value?.product_id ?? "",
  set: id => {
    scannedSku.value = "";
    barcodeUnmatched.value = false;
    selected.value = choices.value.find(product => product.product_id === id) ?? null;
  },
});

let revision = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
function setBarcodePending(pending: boolean) {
  if (checkingBarcode.value === pending) return;
  checkingBarcode.value = pending;
  emit("barcodePending", pending);
}
function rejectBarcode() {
  selected.value = null;
  emit("barcodeRejected");
}
function searchSku(debounce: boolean, fromEnter = false) {
  if (props.disabled) return;
  const currentQuery = query.value;
  const request = ++revision;
  const checking = !!currentQuery && fromEnter && props.selectExactBarcode === true;
  retryBarcode.value = checking;
  setBarcodePending(checking);
  clearTimeout(timer);
  matches.value = [];
  truncated.value = false;
  failed.value = false;
  barcodeUnmatched.value = false;
  scannedSku.value = "";
  loading.value = !!currentQuery;
  if (!currentQuery) return;
  const run = async () => {
    try {
      const result = checking
        ? await api.products(props.companyId, currentQuery, true)
        : await api.catalog(props.companyId, currentQuery, props.tracked ? undefined : 1);
      if (request !== revision) return;
      matches.value = result.products.filter(eligible);
      truncated.value = result.total > result.products.length;
      if (checking) {
        const exact = matches.value.filter(product => product.barcode === currentQuery && !isExcluded(product.product_id));
        if (exact.length === 1) {
          scannedSku.value = exact[0].sku;
          if (selected.value?.product_id !== exact[0].product_id) {
            selected.value = exact[0];
            emit("barcodeSelected");
          }
        } else {
          barcodeUnmatched.value = true;
          rejectBarcode();
        }
      }
    } catch {
      if (request === revision) {
        failed.value = true;
        if (checking) rejectBarcode();
      }
    } finally {
      if (request === revision) {
        loading.value = false;
        setBarcodePending(false);
      }
    }
  };
  if (debounce) timer = setTimeout(run, 250);
  else void run();
}
watch(query, () => searchSku(true), { flush: "sync" });
watch(() => props.disabled, disabled => {
  if (disabled) {
    ++revision;
    clearTimeout(timer);
    loading.value = false;
    setBarcodePending(false);
  } else if (query.value) {
    searchSku(false);
  }
}, { flush: "sync" });
watch(() => !!selected.value && isExcluded(selected.value.product_id), (excluded) => {
  if (excluded) selected.value = null;
}, { immediate: true });
onBeforeUnmount(() => { ++revision; clearTimeout(timer); setBarcodePending(false); });
</script>

<template>
  <label class="block"><span class="font-medium">{{ t(tracked ? "trackingSkuSearch" : "activeSkuSearch") }}</span>
    <input v-model="search" :class="inputClass" type="search" maxlength="64" autocomplete="off" :disabled="disabled"
      :data-test="searchTest + '-sku-search'" @keydown.enter.prevent="searchSku(false, true)" />
  </label>
  <p v-if="selectExactBarcode" class="text-sm">{{ t("receivingBarcodeHint") }}</p>
  <p v-if="scannedSku" class="text-sm" role="status" :data-test="searchTest + '-barcode-selected'">
    {{ t("receivingBarcodeSelected", { sku: scannedSku }) }}
  </p>
  <p v-else-if="barcodeUnmatched" class="text-sm" role="status" :data-test="searchTest + '-barcode-unmatched'">
    {{ t("receivingBarcodeUnmatched") }}
  </p>
  <p v-if="loading" class="text-sm" role="status">{{ t("loading") }}</p>
  <div v-else-if="failed" class="text-sm">
    <p role="alert">{{ t(tracked ? "trackingSkuSearchFailed" : "activeSkuSearchFailed") }}</p>
    <button type="button" :class="[buttonClass, 'border border-slate-500']"
      :data-test="searchTest + '-search-retry'" :disabled="disabled" @click="searchSku(false, retryBarcode)">{{ t("retry") }}</button>
  </div>
  <p v-else-if="truncated" class="text-sm">{{ t("catalogSearchRefine") }}</p>
  <p v-else-if="query && !matches.length" class="text-sm" role="status"
    :data-test="searchTest + '-search-empty'">{{ t("catalogSearchEmpty") }}</p>
  <p v-else-if="query && !candidates.length" class="text-sm" role="status"
    :data-test="searchTest + '-search-not-selectable'">{{ t("skuSearchNotSelectable") }}</p>
  <label class="block"><span class="font-medium">{{ t("product") }}</span>
    <select v-model="selectedId" :class="inputClass" :data-test="selectTest" :required="required" :disabled="disabled || checkingBarcode"
      :aria-invalid="invalid || undefined" :aria-describedby="describedBy">
      <option value="">{{ placeholder ?? "–" }}</option>
      <option v-for="p in choices" :key="p.product_id" :value="p.product_id">{{ p.sku }}<template v-if="p.name && !tracked"> · {{ p.name }}</template></option>
    </select>
  </label>
</template>
