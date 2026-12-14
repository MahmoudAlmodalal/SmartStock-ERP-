<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  api, ApiError, type Balance, type Context, type Location, type Movement,
  type Product, type ReceiptRequest, type ReceiptResult,
} from "./api";
import { applyLocale, dateFormat, LOCALES, locale, numberFormat, t, type Locale } from "./i18n";
import SignIn from "./SignIn.vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import Members from "./Members.vue";
import Catalog from "./Catalog.vue";
import Orders from "./Orders.vue";
import Warehouse from "./Warehouse.vue";
import Finance from "./Finance.vue";
import Reports from "./Reports.vue";
import Repairs from "./Repairs.vue";
import Quotes from "./Quotes.vue";
import BlindCountWorkspace from "./BlindCountWorkspace.vue";
import { formatRoute, parseRoute, VIEWS, type Route, type View } from "./route";
import { applyTheme, theme, THEMES, type Theme } from "./theme";
import { clearPending, loadPending, newOperationRef, pendingKey, savePending } from "./pending";

const ctx = ref<Context | null>(null);
const companyId = ref("");
const logo = import.meta.env.BASE_URL + "logo.svg";
const view = ref<View>("receiving");
const inviteToken = ref(location.hash.match(/^#\/invite\/([\w-]{20,100})$/)?.[1] ?? "");
const joined = ref(false);
const expired = ref(false);
const booting = ref(true);
const authError = ref(false);
const loadingCompany = ref(false);
const reportPending = ref(false);
const reportFailed = ref(false);
let companyEpoch = 0;
let stockPreloadDeferred = false;
const companyReady = computed(() => !loadingCompany.value && !!companyId.value && ctx.value?.company_id === companyId.value);
const isCurrentCompany = (id: string, epoch: number) => companyId.value === id && companyEpoch === epoch;
const products = ref<Product[]>([]);
const locations = ref<Location[]>([]);
const balances = ref<Balance[]>([]);
const movements = ref<Movement[]>([]);

const receiptProduct = ref<SkuSelection | null>(null);
const productId = computed(() => receiptProduct.value?.product_id ?? "");
const locationId = ref("");
const shelfSearch = ref("");
const quantity = ref("");
const serialText = ref("");
const batchNumber = ref("");
const step = ref<"form" | "review" | "done">("form");
const busy = ref(false);
const error = ref<ApiError | null>(null);
const fieldErrors = ref<{ product?: boolean; shelf?: boolean; quantity?: boolean; serials?: boolean; batch?: boolean }>({});
const result = ref<ReceiptResult | null>(null);
const replayed = ref(false);
const pending = ref<ReceiptRequest | null>(null);
const receiptStorageError = ref(false);
const receiptDiscardError = ref(false);

const caps = computed(() => ctx.value?.capabilities ?? []);
const canManageMembers = computed(() => caps.value.includes("manage_memberships") || caps.value.includes("manage_non_owner_memberships"));
const canManageCatalog = computed(() => caps.value.includes("manage_catalog"));
const canManageOrders = computed(() => caps.value.includes("manage_orders"));
const canManageFinance = computed(() => caps.value.includes("manage_invoices"));
const canBlindCount = computed(() => ctx.value?.blind_count_workspace === true);
const canReceive = computed(() => caps.value.includes("receive_stock"));
const product = computed(() => products.value.find((p) => p.product_id === productId.value) ?? receiptProduct.value);
const needsSerial = computed(() => ["serial", "serial_batch"].includes(product.value?.tracking ?? "none"));
const needsBatch = computed(() => ["batch", "serial_batch"].includes(product.value?.tracking ?? "none"));
const serialNumbers = computed(() => serialText.value.split(/[\r\n,]+/).map((value) => value.trim()).filter(Boolean));
const stockIdentifier = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
const selectedShelf = computed(() => locations.value.find((l) => l.location_id === locationId.value));
const shelves = computed(() => {
  const needle = shelfSearch.value.trim().toLowerCase();
  return locations.value.filter(
    (l) => l.active && (!needle || l.location_code.toLowerCase().includes(needle) || l.warehouse_name.toLowerCase().includes(needle)),
  );
});
const key = computed(() =>
  ctx.value ? pendingKey(location.origin, companyId.value, ctx.value.user.login) : "",
);
const totalFor = (b: Balance) => numberFormat.value.format(Number(b.total_quantity));
const fmt = (q: string) => numberFormat.value.format(Number(q));
const when = (iso: string) => dateFormat.value.format(new Date(iso));
const shelfName = (id: string) => {
  const l = locations.value.find((x) => x.location_id === id);
  return l ? { code: l.location_code, warehouse: l.warehouse_name } : { code: id, warehouse: "" };
};

const linkedOrder = ref<Pick<Route, "companyId" | "orderReference">>();
const linkedOrderReference = computed(() => view.value === "orders" && linkedOrder.value?.companyId === companyId.value
  ? linkedOrder.value.orderReference : undefined);

async function boot() {
  try {
    ctx.value = await api.context();
    const stored = localStorage.getItem("smartstock:company");
    const route = parseRoute(location.hash);
    linkedOrder.value = route.orderReference ? route : undefined;
    const wanted = route.companyId || new URLSearchParams(location.search).get("company") || stored;
    companyId.value =
      ctx.value.companies.find((c) => c.company_id === wanted)?.company_id ??
      ctx.value.companies[0]?.company_id ?? "";
    view.value = route.view;
    if (companyId.value) await loadCompany();
  } catch (e) {
    if (e instanceof ApiError && e.code === "authentication_required") authError.value = true;
    else error.value = e as ApiError;
  } finally {
    booting.value = false;
  }
}

async function loadCompany() {
  const id = companyId.value;
  const epoch = ++companyEpoch;
  loadingCompany.value = true;
  reportPending.value = reportFailed.value = false;
  receiptProduct.value = null;
  locationId.value = quantity.value = shelfSearch.value = serialText.value = batchNumber.value = "";
  products.value = [];
  locations.value = [];
  balances.value = [];
  movements.value = [];
  step.value = "form";
  result.value = null;
  error.value = null;
  fieldErrors.value = {};
  pending.value = null;
  receiptStorageError.value = receiptDiscardError.value = false;

  try {
    const selected = await api.context(id);
    if (!isCurrentCompany(id, epoch)) return;
    if (selected.company_id !== id) throw new ApiError("permission_denied", 403, "Company context did not match");
    ctx.value = selected;
    localStorage.setItem("smartstock:company", id);
    syncHash();
    pending.value = loadPending(localStorage, key.value);
    stockPreloadDeferred = view.value === "blindCount";
    if (!stockPreloadDeferred) await refresh();
  } catch (e) {
    if (isCurrentCompany(id, epoch)) {
      noteSession(e);
      error.value = e as ApiError;
    }
  } finally {
    if (isCurrentCompany(id, epoch)) loadingCompany.value = false;
  }
}

async function refreshCapabilities() {
  const id = companyId.value;
  const epoch = companyEpoch;
  try {
    const selected = await api.context(id);
    if (isCurrentCompany(id, epoch) && selected.company_id === id) ctx.value = selected;
  } catch (e) {
    if (isCurrentCompany(id, epoch)) noteSession(e);
  }
}

async function acceptInvite() {
  busy.value = true;
  error.value = null;
  try {
    const result = await api.acceptInvitation(inviteToken.value);
    history.replaceState(null, "", `#/${result.company_id}/receiving`);
    inviteToken.value = "";
    joined.value = true;
    await boot();
  } catch (e) {
    noteSession(e);
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}

function syncHash() {
  if (inviteToken.value) return;
  const next = formatRoute({ companyId: companyId.value, view: view.value, orderReference: linkedOrderReference.value });
  if (next && location.hash !== next) history.replaceState(null, "", next);
}

function noteSession(e: unknown) {
  if (e instanceof ApiError && e.code === "authentication_required") expired.value = true;
}

function onHashChange() {
  const invite = location.hash.match(/^#\/invite\/([\w-]{20,100})$/)?.[1];
  if (invite) { inviteToken.value = invite; return; }
  const route = parseRoute(location.hash);
  linkedOrder.value = route.orderReference ? route : undefined;
  view.value = route.view;
  if (route.companyId && route.companyId !== companyId.value && ctx.value?.companies.some((c) => c.company_id === route.companyId)) {
    companyId.value = route.companyId;
  }
}

async function signOut() {
  try { await api.logout(); } finally { location.href = "/smartstock"; }
}

async function refresh() {
  const id = companyId.value;
  const epoch = companyEpoch;
  const [p, l, b, m] = await Promise.all([
    canReceive.value ? api.products(id) : Promise.resolve({ products: [] as Product[] }),
    api.locations(id),
    api.balances(id),
    api.movements(id),
  ]).catch((e) => {
    if (isCurrentCompany(id, epoch)) {
      noteSession(e);
      error.value = e as ApiError;
    }
    return [{ products: products.value }, { locations: locations.value }, { balances: balances.value }, { movements: movements.value }] as const;
  });
  if (!isCurrentCompany(id, epoch)) return;
  products.value = p.products;
  locations.value = l.locations;
  balances.value = b.balances;
  movements.value = m.movements;
  if (products.value.length === 1 && !receiptProduct.value) receiptProduct.value = products.value[0];
}

async function downloadReport() {
  if (!companyReady.value || expired.value || reportPending.value) return;
  const id = companyId.value;
  const epoch = companyEpoch;
  reportPending.value = true;
  reportFailed.value = false;
  try {
    const r = await api.stockReport(id);
    if (!isCurrentCompany(id, epoch) || expired.value) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob(["\ufeff" + r.csv], { type: "text/csv" }));
    link.download = r.filename;
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    if (isCurrentCompany(id, epoch)) {
      noteSession(e);
      reportFailed.value = true;
    }
  } finally {
    if (isCurrentCompany(id, epoch)) reportPending.value = false;
  }
}

function validate(): boolean {
  fieldErrors.value = {
    product: !product.value?.unit_code,
    shelf: !selectedShelf.value,
    quantity: !/^[1-9]\d{0,8}$/.test(quantity.value.trim()),
    serials: needsSerial.value && (serialNumbers.value.length !== Number(quantity.value) || serialNumbers.value.length > 1000
      || serialNumbers.value.some((value) => !stockIdentifier.test(value))
      || new Set(serialNumbers.value.map((value) => value.toLowerCase())).size !== serialNumbers.value.length),
    batch: needsBatch.value && !stockIdentifier.test(batchNumber.value.trim()),
  };
  return !Object.values(fieldErrors.value).some(Boolean);
}

function toReview() {
  if (expired.value || busy.value || pending.value || !companyReady.value) return;
  error.value = null;
  receiptStorageError.value = false;
  if (validate()) step.value = "review";
}

function clearSettledReceipt(receiptKey: string, operationRef: string) {
  try {
    clearPending(localStorage, receiptKey, operationRef);
  } catch {
    // Browser cleanup cannot change the server's answer. A retained reference can be replayed.
  }
}

async function send(request: ReceiptRequest) {
  if (expired.value || busy.value || !companyReady.value || request.company_id !== companyId.value) return;
  const receiptKey = key.value;
  const isCurrentReceipt = () => companyReady.value && key.value === receiptKey && pending.value?.operation_ref === request.operation_ref;
  busy.value = true;
  error.value = null;
  try {
    const { status, data } = await api.postReceipt(request);
    clearSettledReceipt(receiptKey, request.operation_ref);
    if (!isCurrentReceipt()) return;
    pending.value = null;
    result.value = data;
    replayed.value = status === 200;
    step.value = "done";
    await refresh();
  } catch (e) {
    const failure = e as ApiError;
    if (!failure.uncertain && failure.code !== "authentication_required") clearSettledReceipt(receiptKey, request.operation_ref);
    if (!isCurrentReceipt()) return;
    error.value = failure;
    noteSession(failure);
    if (failure.code === "authentication_required") {
      // Keep the review and the saved reference. Sending stays blocked until sign-in.
      step.value = "review";
    } else if (failure.uncertain) {
      step.value = "form";
    } else {
      pending.value = null;
      step.value = failure.code === "unit_mismatch" ? "form" : "review";
      if (failure.code === "unit_mismatch") {
        await refresh();
        const selected = receiptProduct.value;
        if (isCurrentReceipt() && selected && !products.value.some(row => row.product_id === selected.product_id)) {
          const catalog = await api.products(request.company_id, selected.sku).catch(() => undefined);
          if (isCurrentReceipt() && receiptProduct.value?.product_id === selected.product_id) {
            receiptProduct.value = catalog?.products.find(row => row.product_id === selected.product_id && row.active) ?? null;
          }
        }
      }
    }
  } finally {
    busy.value = false;
  }
}

function confirm() {
  const unit = product.value?.unit_code;
  if (expired.value || busy.value || pending.value || !companyReady.value || !unit || !selectedShelf.value) return;
  const request: ReceiptRequest = {
    company_id: companyId.value,
    product_id: productId.value,
    warehouse_id: selectedShelf.value.warehouse_id,
    location_id: locationId.value,
    operation_ref: newOperationRef(),
    quantity: quantity.value.trim(),
    expected_unit_code: unit,
    ...(needsSerial.value ? { serial_numbers: serialNumbers.value } : {}),
    ...(needsBatch.value ? { batch_number: batchNumber.value.trim() } : {}),
  };
  // Keep the reference before sending so a reload can retry the same one.
  receiptStorageError.value = false;
  try {
    savePending(localStorage, key.value, request);
  } catch {
    receiptStorageError.value = true;
    return;
  }
  pending.value = request;
  return send(request);
}

function retryPending() {
  receiptDiscardError.value = false;
  if (pending.value) return send(pending.value);
}
function discardPending() {
  if (busy.value || !pending.value) return;
  try {
    clearPending(localStorage, key.value, pending.value.operation_ref);
  } catch {
    receiptDiscardError.value = true;
    return;
  }
  pending.value = null;
  receiptDiscardError.value = false;
  again();
}
function again() {
  step.value = "form";
  result.value = null;
  quantity.value = "";
  serialText.value = batchNumber.value = "";
  locationId.value = "";
  error.value = null;
}

watch(companyId, (next, previous) => {
  if (linkedOrder.value && linkedOrder.value.companyId !== next) linkedOrder.value = undefined;
  if (previous && next && ctx.value) void loadCompany();
});
watch([productId, () => product.value?.tracking, () => product.value?.unit_code], () => {
  serialText.value = batchNumber.value = "";
});
watch([view, companyReady], ([target, ready]) => {
  syncHash();
  if (ready && stockPreloadDeferred && (target === "receiving" || target === "stock")) {
    stockPreloadDeferred = false;
    void refresh();
  }
});
onMounted(() => {
  window.addEventListener("hashchange", onHashChange);
  window.addEventListener("focus", checkSession);
  return boot();
});
onBeforeUnmount(() => {
  window.removeEventListener("hashchange", onHashChange);
  window.removeEventListener("focus", checkSession);
});
async function checkSession() {
  if (!ctx.value || expired.value || view.value === "blindCount") return;
  try { await api.context(); } catch (e) { noteSession(e); }
}
async function reloadBlindCountSession() {
  if (view.value !== "blindCount") return;
  ctx.value = null;
  booting.value = true;
  await boot();
}
const setTheme = (e: Event) =>
  applyTheme((e.target as HTMLSelectElement).value as Theme, document, localStorage, matchMedia("(prefers-color-scheme: dark)").matches);
const setLocale = (e: Event) => applyLocale((e.target as HTMLSelectElement).value as Locale, document, localStorage);
const input = "mt-1 block w-full min-h-11 rounded border border-slate-400 bg-white px-3 text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:bg-slate-800 dark:text-slate-100";
const button = "min-h-11 rounded px-4 font-medium focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-600 disabled:opacity-50";
</script>

<template>
  <a href="#main" class="sr-only focus:not-sr-only focus:absolute focus:z-10 focus:bg-white focus:p-3" data-test="skip">{{ t("skipToContent") }}</a>
  <div class="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-900 dark:text-slate-100">
    <header class="flex flex-wrap items-center gap-4 border-b border-slate-300 bg-white px-4 py-3 dark:border-slate-700 dark:bg-slate-800">
      <h1 class="flex items-center gap-2 text-lg font-semibold"><img :src="logo" alt="" class="h-8 w-8" />{{ t("appName") }}</h1>
      <label v-if="ctx && ctx.companies.length" class="flex items-center gap-2 text-sm">
        {{ t("company") }}
        <select v-model="companyId" class="min-h-11 rounded border border-slate-400 bg-white px-2 dark:bg-slate-800" data-test="company">
          <option v-for="c in ctx.companies" :key="c.company_id" :value="c.company_id">{{ c.name }}</option>
        </select>
      </label>
      <nav v-if="companyReady" :aria-label="t('navLabel')" class="flex flex-wrap gap-1">
        <a v-for="v in VIEWS.filter((x) => (!['members', 'reports'].includes(x) || canManageMembers) && (x !== 'catalog' || canManageCatalog) && (!['orders', 'quotes', 'repairs'].includes(x) || canManageOrders) && (x !== 'finance' || canManageFinance) && (x !== 'blindCount' || canBlindCount))" :key="v" :href="formatRoute({ companyId, view: v })" :aria-current="view === v ? 'page' : undefined"
           class="flex min-h-11 items-center rounded px-3 text-sm focus:outline-none focus:ring-2 focus:ring-blue-600"
           :class="view === v ? 'bg-blue-700 text-white' : 'hover:bg-slate-100 dark:hover:bg-slate-700'" :data-test="'nav-' + v">
          {{ t("nav" + v[0].toUpperCase() + v.slice(1)) }}
        </a>
      </nav>
      <div class="ms-auto flex flex-wrap items-center gap-3 text-sm">
        <label class="flex items-center gap-2">
          {{ t("theme") }}
          <select :value="theme" class="min-h-11 rounded border border-slate-400 bg-white px-2 dark:bg-slate-800" data-test="theme" @change="setTheme">
            <option v-for="th in THEMES" :key="th" :value="th">{{ t("theme" + th[0].toUpperCase() + th.slice(1)) }}</option>
          </select>
        </label>
        <label class="flex items-center gap-2">
          {{ t("language") }}
          <select :value="locale" class="min-h-11 rounded border border-slate-400 bg-white px-2 dark:bg-slate-800" data-test="locale" @change="setLocale">
            <option v-for="l in LOCALES" :key="l.code" :value="l.code">{{ l.label }}</option>
          </select>
        </label>
        <template v-if="ctx">
          <span class="text-slate-600 dark:text-slate-300" data-test="user">{{ ctx.user.name }}</span>
          <button type="button" class="min-h-11 rounded border border-slate-500 px-3 focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="sign-out" @click="signOut">{{ t("signOut") }}</button>
        </template>
      </div>
    </header>

    <main id="main" tabindex="-1" class="mx-auto max-w-3xl space-y-6 p-4">
      <p v-if="booting || loadingCompany" role="status">{{ t("loading") }}</p>

      <div v-if="expired && ctx" role="alert" class="rounded border border-amber-600 bg-amber-50 p-4 text-amber-900" data-test="expired">
        <p class="font-semibold">{{ t("sessionExpiredTitle") }}</p>
        <p class="mt-1 text-sm">{{ t("sessionExpiredBody") }}</p>
        <a class="mt-2 inline-block underline" href="/smartstock">{{ t("signIn") }}</a>
      </div>

      <SignIn v-if="authError" />

      <section v-else-if="ctx && inviteToken" class="rounded border border-slate-300 bg-white p-6 dark:border-slate-700 dark:bg-slate-800" data-test="join">
        <h2 class="mb-2 text-xl font-semibold">{{ t("joinTitle") }}</h2>
        <p class="mb-3">{{ t("joinBody") }}</p>
        <div v-if="error" role="alert" class="mb-3 rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="join-error">✕ {{ t("errors." + error.code) }}</div>
        <button type="button" class="min-h-11 rounded bg-blue-700 px-4 font-medium text-white focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50" :disabled="busy || expired" data-test="join-accept" @click="acceptInvite">{{ t("joinAccept") }}</button>
      </section>

      <p v-else-if="ctx && !ctx.companies.length" role="alert">{{ t("noCompanies") }}</p>

      <p v-else-if="ctx && companyId && !companyReady && !loadingCompany && error" role="alert" data-test="company-load-error">{{ t("errors." + error.code) }}</p>

      <template v-else-if="ctx && companyReady">
        <p v-if="joined" role="status" class="rounded border border-green-700 bg-green-50 p-3 text-green-900" data-test="joined">✓ {{ t("joinDone") }}</p>
        <template v-if="view === 'blindCount' && !expired">
          <BlindCountWorkspace v-if="canBlindCount" :key="companyId + ':' + ctx.user.login" :company-id="companyId"
            :login="ctx.user.login" :review-enabled="ctx.blind_count_review === true" @session-changed="reloadBlindCountSession" />
          <p v-else role="alert" data-test="blind-count-denied">{{ t("blindCountUnavailable") }}</p>
        </template>
        <Orders v-if="view === 'orders'" :key="companyId + ':' + (linkedOrderReference ?? '')" :company-id="companyId"
          :user-login="ctx.user.login" :billing-required="ctx.sales_billing_required" :initial-order-reference="linkedOrderReference" />
        <Finance v-if="view === 'finance'" :key="companyId" :company-id="companyId" />
        <Reports v-if="view === 'reports'" :key="companyId + ':' + ctx.user.login" :company-id="companyId"
          :user-login="ctx.user.login" :can-schedule="canManageOrders" />
        <Quotes v-if="view === 'quotes'" :key="companyId + ':' + ctx.user.login" :company-id="companyId" :user-login="ctx.user.login" />
        <Repairs v-if="view === 'repairs' && canManageOrders" :key="companyId + ':' + ctx.user.login" :company-id="companyId"
          :user-login="ctx.user.login" :billing-required="ctx.sales_billing_required" />
        <Catalog v-if="view === 'catalog'" :key="companyId" :company-id="companyId" :user-login="ctx.user.login" />
        <Warehouse v-if="view === 'warehouse'" :key="companyId" :company-id="companyId" />
        <Members v-if="view === 'members'" :key="companyId" :company-id="companyId" :self-login="ctx.user.login" :can-manage-owners="caps.includes('manage_memberships')" :can-edit-profile="caps.includes('manage_company_profile')" @ownership-changed="refreshCapabilities" />
        <section v-if="pending && view === 'receiving'" role="alert" class="rounded border border-amber-600 bg-amber-50 p-4 text-amber-900" data-test="pending">
          <h2 class="font-semibold">{{ t("pendingTitle") }}</h2>
          <p class="mt-1 text-sm">{{ t("pendingBody") }}</p>
          <p class="mt-1 text-sm">{{ t("pendingDiscardNote") }}</p>
          <p v-if="receiptDiscardError" class="mt-1 text-sm" data-test="receipt-discard-error">{{ t("pendingDiscardError") }}</p>
          <p class="mt-1 text-sm"><span class="num">{{ fmt(pending.quantity) }}</span> {{ pending.expected_unit_code }} · {{ shelfName(pending.location_id).warehouse }} <span class="code">{{ shelfName(pending.location_id).code }}</span></p>
          <div class="mt-3 flex gap-3">
            <button :class="[button, 'bg-blue-700 text-white']" :disabled="busy || expired" data-test="retry-pending" @click="retryPending">{{ t("pendingRetry") }}</button>
            <button :class="[button, 'border border-slate-500']" :disabled="busy" @click="discardPending">{{ t("pendingDiscard") }}</button>
          </div>
        </section>

        <section v-if="view === 'receiving'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h2 class="mb-3 text-xl font-semibold">{{ t("title") }}</h2>

          <p v-if="!canReceive" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="denied">{{ t("noReceive") }}</p>

          <div v-else-if="step === 'done' && result" role="status" class="space-y-3" data-test="done">
            <p class="font-semibold text-green-800 dark:text-green-300">✓ {{ t("receiptSaved") }}</p>
            <p v-if="replayed" class="text-sm">{{ t("receiptReplayed") }}</p>
            <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
              <dt>{{ t("receiptRef") }}</dt><dd class="code">{{ result.movement_id }}</dd>
              <dt>{{ t("colShelf") }}</dt><dd>{{ shelfName(result.location_id).warehouse }} <span class="code">{{ shelfName(result.location_id).code }}</span></dd>
              <dt>{{ t("colQty") }}</dt><dd class="num">{{ fmt(result.quantity) }} {{ result.unit }}</dd>
            </dl>
            <button :class="[button, 'bg-blue-700 text-white']" data-test="again" @click="again">{{ t("newReceipt") }}</button>
          </div>

          <form v-else novalidate class="space-y-4" @submit.prevent="step === 'form' ? toReview() : confirm()">
            <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="error">
              ✕ {{ t("errors." + error.code) }}
            </div>

            <template v-if="step === 'form'">
              <ActiveSkuPicker v-model="receiptProduct" :company-id="companyId" :products="products"
                search-test="receiving" select-test="product" :input-class="input" :button-class="button"
                :invalid="fieldErrors.product" :described-by="fieldErrors.product ? 'e-product' : undefined"
                :placeholder="t('productPlaceholder')" />
              <span v-if="fieldErrors.product" id="e-product" class="text-sm text-red-700">✕ {{ t("fieldErrors.product") }}</span>

              <p v-if="product" class="text-sm">{{ t("unit") }}: <span class="code" data-test="unit">{{ product.unit_code }}</span></p>

              <fieldset>
                <legend class="font-medium">{{ t("shelf") }}</legend>
                <input v-model="shelfSearch" type="search" :class="input" :placeholder="t('shelfSearch')" :aria-label="t('shelfSearch')" data-test="shelf-search" />
                <p v-if="!locations.length" class="mt-2 text-sm" data-test="no-shelves">{{ t("noShelves") }}</p>
                <p v-else-if="!shelves.length" class="mt-2 text-sm">{{ t("noMatches") }}</p>
                <div class="mt-2 space-y-1" role="radiogroup" :aria-invalid="!!fieldErrors.shelf" aria-describedby="e-shelf">
                  <label v-for="l in shelves" :key="l.location_id" class="flex min-h-11 cursor-pointer items-center gap-3 rounded border border-slate-300 px-3 dark:border-slate-600" :class="{ 'ring-2 ring-blue-600': l.location_id === locationId }">
                    <input v-model="locationId" type="radio" name="shelf" :value="l.location_id" />
                    <span>{{ l.warehouse_name }}</span><span class="code font-semibold">{{ l.location_code }}</span>
                  </label>
                </div>
                <span v-if="fieldErrors.shelf" id="e-shelf" class="text-sm text-red-700">✕ {{ t("fieldErrors.shelf") }}</span>
              </fieldset>

              <label class="block">
                <span class="font-medium">{{ t("quantity") }}</span>
                <input v-model="quantity" inputmode="numeric" autocomplete="off" :class="[input, 'num']" :aria-invalid="!!fieldErrors.quantity" aria-describedby="e-qty" data-test="quantity" />
                <span v-if="fieldErrors.quantity" id="e-qty" class="text-sm text-red-700">✕ {{ t("fieldErrors.quantity") }}</span>
              </label>
              <label v-if="needsSerial" class="block">
                <span class="font-medium">{{ t("receiptSerials") }}</span>
                <textarea v-model="serialText" :class="input" rows="3" :aria-invalid="!!fieldErrors.serials" data-test="receipt-serials"></textarea>
                <span v-if="fieldErrors.serials" class="text-sm text-red-800 dark:text-red-300">{{ t("receiptSerialError") }}</span>
              </label>
              <label v-if="needsBatch" class="block">
                <span class="font-medium">{{ t("trackingBatchNumber") }}</span>
                <input v-model="batchNumber" :class="input" maxlength="80" :aria-invalid="!!fieldErrors.batch" data-test="receipt-batch">
                <span v-if="fieldErrors.batch" class="text-sm text-red-800 dark:text-red-300">{{ t("receiptBatchError") }}</span>
              </label>

              <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="expired || busy || !!pending" data-test="review">{{ t("review") }}</button>
            </template>

            <template v-else>
              <p class="rounded bg-slate-100 p-3 dark:bg-slate-700" data-test="review-line">
                {{ t("reviewLine", { quantity: fmt(quantity), unit: product?.unit_code ?? "", sku: product?.sku ?? "", warehouse: selectedShelf?.warehouse_name ?? "", shelf: selectedShelf?.location_code ?? "" }) }}
              </p>
              <p v-if="needsBatch" class="text-sm">{{ t("trackingBatchNumber") }} · <span class="code">{{ batchNumber }}</span></p>
              <p v-if="needsSerial" class="break-words text-sm">{{ t("trackingSerialNumber") }} · <span class="code">{{ serialNumbers.join(", ") }}</span></p>
              <p v-if="receiptStorageError" role="alert" class="text-sm text-red-800 dark:text-red-300" data-test="receipt-storage-error">{{ t("receiptStorageError") }}</p>
              <div class="flex gap-3">
                <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || expired || !!pending" data-test="confirm">{{ busy ? t("posting") : t("confirm") }}</button>
                <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="step = 'form'">{{ t("edit") }}</button>
              </div>
            </template>
          </form>
        </section>

        <section v-if="view === 'receiving' || view === 'stock'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h2 class="mb-2 text-lg font-semibold">{{ view === "stock" ? t("stockTitle") : t("balances") }}</h2>
          <button v-if="view === 'stock'" type="button" class="mb-2 min-h-11 rounded border border-slate-500 px-3 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="report-download" :disabled="expired || reportPending" :aria-busy="reportPending" @click="downloadReport">{{ t("reportDownload") }}</button>
          <p v-if="view === 'stock' && reportFailed" role="alert" class="mb-2 text-sm text-red-800 dark:text-red-300" data-test="report-error">{{ t("reportDownloadFailed") }}</p>
          <p v-if="!balances.length" class="text-sm">{{ t("noBalances") }}</p>
          <div v-for="b in balances" :key="b.product_id" class="mb-3" data-test="balance">
            <p class="font-medium"><span class="code">{{ b.sku }}</span> · {{ t("total") }}: <span class="num" data-test="total">{{ totalFor(b) }}</span> {{ b.unit_code }}</p>
            <table class="mt-1 w-full text-sm">
              <thead><tr class="text-start text-slate-600 dark:text-slate-300"><th class="text-start">{{ t("colShelf") }}</th><th class="text-end">{{ t("colQty") }}</th></tr></thead>
              <tbody>
                <tr v-for="l in b.locations" :key="l.location_id" class="border-t border-slate-200 dark:border-slate-700">
                  <td class="py-1">{{ shelfName(l.location_id).warehouse }} <span class="code">{{ l.location_code }}</span></td>
                  <td class="num text-end">{{ fmt(l.quantity) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section v-if="view === 'receiving' || view === 'stock'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h2 class="mb-2 text-lg font-semibold">{{ t("movements") }}</h2>
          <p v-if="!movements.length" class="text-sm">{{ t("noMovements") }}</p>
          <table v-else class="w-full text-sm">
            <thead><tr class="text-slate-600 dark:text-slate-300"><th class="text-start">{{ t("colWhen") }}</th><th class="text-start">{{ t("colShelf") }}</th><th class="text-end">{{ t("colQty") }}</th><th class="text-start ps-4">{{ t("colActor") }}</th></tr></thead>
            <tbody>
              <tr v-for="m in movements" :key="m.movement_id" class="border-t border-slate-200 dark:border-slate-700" data-test="movement">
                <td class="py-1">{{ when(m.posted_at) }}</td>
                <td><span class="code">{{ shelfName(m.location_id).code }}</span></td>
                <td class="num text-end">+{{ fmt(m.quantity) }}</td>
                <td class="ps-4">{{ m.actor }}</td>
              </tr>
            </tbody>
          </table>
        </section>
      </template>

      <div v-else-if="error" role="alert">{{ t("errors." + error.code) }}</div>
    </main>
  </div>
</template>
