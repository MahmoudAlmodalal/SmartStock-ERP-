<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import BlindCountScopeCard from "./BlindCountScopeCard.vue";
import BlindCountStart from "./BlindCountStart.vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, ApiError, type BlindCountScope, type Location, type Product } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; login: string; reviewEnabled?: boolean }>();
const emit = defineEmits<{ "session-changed": [] }>();
const hasDraft = ref(false);
const products = ref<Product[]>([]);
const selected = ref<SkuSelection | null>(null);
const locations = ref<Location[]>([]);
const locationId = ref("");
const search = ref("");
const page = ref(1);
const hasNext = ref(false);
const shelvesError = ref(false);
const productsError = ref(false);
const shelvesBusy = ref(false);
const preview = ref<BlindCountScope | null>(null);
const previewBusy = ref(false);
const previewError = ref("");
const previewMismatch = ref(false);
const scope = computed(() => selected.value && locationId.value ? {
  company_id: props.companyId, location_id: locationId.value, product_id: selected.value.product_id,
} : null);

let shelfRevision = 0, previewRevision = 0, companyRevision = 0;
let shelfTimer: ReturnType<typeof setTimeout> | undefined;
let sessionChangeSent = false;
function noteSessionFailure(error: unknown) {
  if (error instanceof ApiError && error.code === "authentication_required" && !sessionChangeSent) {
    sessionChangeSent = true;
    ++previewRevision;
    previewBusy.value = false;
    preview.value = null;
    emit("session-changed");
  }
}


function loadShelves(delay = false) {
  const revision = ++shelfRevision;
  const company = props.companyId;
  const currentPage = page.value;
  const query = search.value.trim();
  clearTimeout(shelfTimer);
  shelfTimer = undefined;
  shelvesBusy.value = true;
  shelvesError.value = false;
  locations.value = [];
  hasNext.value = false;
  const run = async () => {
    try {
      const result = await api.locations(company, query || undefined, currentPage);
      if (revision !== shelfRevision) return;
      const lastPage = Math.max(1, Math.ceil(result.total / 100));
      if (!result.locations.length && Number.isSafeInteger(lastPage) && currentPage > lastPage) {
        // Keep the same read-only search when its last page disappears.
        page.value = lastPage;
        locationId.value = "";
        loadShelves();
        return;
      }
      locations.value = result.locations.filter(shelf => shelf.active);
      hasNext.value = currentPage * 100 < result.total;
    } catch (error) {
      if (revision === shelfRevision) {
        shelvesError.value = true;
        noteSessionFailure(error);
      }
    } finally {
      if (revision === shelfRevision) shelvesBusy.value = false;
    }
  };
  if (delay) shelfTimer = setTimeout(() => { shelfTimer = undefined; void run(); }, 250);
  else void run();
}

function searchShelves(event: Event) {
  search.value = (event.target as HTMLInputElement).value;
  locationId.value = "";
  page.value = 1;
  loadShelves(true);
}

function submitShelfSearch() {
  // A scanner's Enter completes only the shelf search, never the count preview.
  if (shelfTimer !== undefined) loadShelves();
}

function shelfPage(step: number) {
  page.value += step;
  locationId.value = "";
  loadShelves();
}

async function loadProducts() {
  const revision = ++companyRevision;
  productsError.value = false;
  try {
    const result = await api.catalog(props.companyId, undefined, 1);
    if (revision === companyRevision) products.value = result.products;
  } catch (error) {
    if (revision === companyRevision) {
      productsError.value = true;
      noteSessionFailure(error);
    }
  }
}

watch(() => props.companyId, () => {
  sessionChangeSent = false;
  locationId.value = search.value = "";
  page.value = 1;
  selected.value = null;
  products.value = [];
  loadShelves();
  void loadProducts();
}, { immediate: true });

watch(scope, () => {
  ++previewRevision;
  preview.value = null;
  previewBusy.value = false;
  previewError.value = "";
  previewMismatch.value = false;
}, { flush: "sync" });

function reloadPreviewShelf() {
  locationId.value = "";
  loadShelves();
}

async function inspectScope() {
  if (!scope.value || previewBusy.value || previewMismatch.value || sessionChangeSent) return;
  const chosen = scope.value;
  const shelf = locations.value.find(row => row.location_id === chosen.location_id);
  if (!shelf) return;
  const revision = ++previewRevision;
  preview.value = null;
  previewError.value = "";
  previewBusy.value = true;
  try {
    const result = await api.previewBlindCount(chosen);
    if (revision !== previewRevision) return;
    if (result?.location_id !== chosen.location_id || result.product_id !== chosen.product_id ||
      result.warehouse_id !== shelf.warehouse_id || result.location_code !== shelf.location_code ||
      result.unit_code !== "pcs" || !result.warehouse_name) {
      previewMismatch.value = true;
      return;
    }
    preview.value = result;
  } catch (e) {
    if (revision === previewRevision) {
      previewError.value = e instanceof ApiError ? e.code : "unknown";
      noteSessionFailure(e);
    }
  } finally {
    if (revision === previewRevision) previewBusy.value = false;
  }
}

onBeforeUnmount(() => {
  ++companyRevision;
  ++shelfRevision;
  ++previewRevision;
  clearTimeout(shelfTimer);
});

const input = "mt-1 block w-full min-h-11 rounded border border-slate-400 bg-white px-3 dark:bg-slate-800";
const button = "min-h-11 rounded border border-slate-500 px-4 disabled:opacity-50";
</script>

<template>
  <section class="space-y-4 rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800" data-test="blind-count-workspace">
    <h2 class="text-xl font-semibold">{{ t("navBlindCount") }}</h2>
    <p>{{ t("blindCountPreviewHelp") }}</p>
    <form v-if="!hasDraft" class="space-y-3" @submit.prevent="inspectScope">
      <label class="block">{{ t("blindCountShelfSearch") }}
        <input :value="search" type="search" :class="input" maxlength="64" autocomplete="off"
          data-test="blind-count-shelf-search" @input="searchShelves" @keydown.enter.prevent="submitShelfSearch">
      </label>
      <p v-if="shelvesBusy" role="status">{{ t("loading") }}</p>
      <div v-else-if="shelvesError" role="alert">
        <span>{{ t("errors.unknown") }}</span>
        <button type="button" :class="button" @click="loadShelves()">{{ t("retry") }}</button>
      </div>
      <p v-if="!shelvesBusy && !shelvesError && !locations.length" role="status" data-test="blind-count-no-active-shelves">
        {{ t("blindCountNoActiveShelves") }}
      </p>
      <label class="block">{{ t("colShelf") }}
        <select v-model="locationId" :class="input" data-test="blind-count-shelf" required :disabled="shelvesBusy">
          <option value="">–</option>
          <option v-for="shelf in locations" :key="shelf.location_id" :value="shelf.location_id">
            {{ shelf.warehouse_name }} · {{ shelf.location_code }}<template v-if="shelf.label"> · {{ shelf.label }}</template>
          </option>
        </select>
      </label>
      <div v-if="page > 1 || hasNext" class="flex gap-2">
        <button type="button" :class="button" :disabled="shelvesBusy || page <= 1" @click="shelfPage(-1)">{{ t("blindCountPrev") }}</button>
        <button type="button" :class="button" :disabled="shelvesBusy || !hasNext" data-test="blind-count-next-shelves" @click="shelfPage(1)">{{ t("blindCountNext") }}</button>
      </div>
      <div v-if="productsError" role="alert">
        <span>{{ t("errors.unknown") }}</span>
        <button type="button" :class="button" @click="loadProducts">{{ t("retry") }}</button>
      </div>
      <ActiveSkuPicker :key="companyId" v-model="selected" :company-id="companyId" :products="products" ordinary-pieces required
        search-test="blind-count" select-test="blind-count-product" :input-class="input" :button-class="button" />
      <button type="submit" :class="button" :disabled="!scope || previewBusy || previewMismatch" data-test="blind-count-preview">{{ t("blindCountPreview") }}</button>
    </form>
    <div v-if="previewMismatch" class="space-y-2" data-test="blind-count-preview-mismatch">
      <p role="alert">{{ t("blindCountScopeMismatch") }}</p>
      <button type="button" :class="button" data-test="blind-count-reload-shelves" @click="reloadPreviewShelf">
        {{ t("blindCountReloadShelves") }}
      </button>
    </div>
    <p v-if="previewError" role="alert" data-test="blind-count-preview-error">{{ t("errors." + previewError) }}</p>
    <BlindCountScopeCard v-if="preview && !hasDraft" :scope="preview" data-test="blind-count-scope" />
    <BlindCountStart :company-id="companyId" :login="login" :scope="preview" :button-class="button" :review-enabled="reviewEnabled"
      @has-draft="hasDraft = $event" @session-changed="emit('session-changed')" />
  </section>
</template>
