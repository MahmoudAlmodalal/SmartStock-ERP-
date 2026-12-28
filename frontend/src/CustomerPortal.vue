<script setup lang="ts">
import { publicReference } from "./displayCode";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type PortalAccount, type PortalOrder, type PortalShipment } from "./api";
import { applyLocale, locale, LOCALES, t, type Locale } from "./i18n";
import SectionLinks from "./SectionLinks.vue";
import { applyTheme, theme, THEMES, type Theme } from "./theme";
import SignIn from "./SignIn.vue";

const portalRoot = ref<HTMLElement | null>(null);
const accounts = ref<PortalAccount[] | null>(null);
const search = ref("");
const applied = ref("");
const accountId = ref("");
const view = ref<Awaited<ReturnType<typeof api.portalOrders>> | null>(null);
const repairs = ref<Awaited<ReturnType<typeof api.portalRepairs>> | null>(null);
const showRepairPage = computed(() => !!repairs.value && (repairs.value.repairs.length > 0
  || repairs.value.page > 1 || repairs.value.has_more));
const returned = ref<{ order: PortalOrder; shipment: PortalShipment; reason: string; checkedMissing?: boolean } | null>(null);
const devices = ref<{ delivery: string; rows: Awaited<ReturnType<typeof api.portalWarranties>>["devices"] } | null>(null);
const error = ref<ApiError | null>(null);
const signIn = ref(false);
const busy = ref(false);
const documentBusy = ref(false);
const failedRecordRead = ref<{ account: string; query: string } | null>(null);
const acknowledgedReturn = ref<{ page: number; delivery: string } | null>(null);
const uncertainReturn = ref<{ account: string; orderId: string; delivery: string; known: string[]; reason: string; page: number; locationMissing?: boolean } | null>(null);
let documentRevision = 0;
const button = "action";
const input = "field";
const card = "panel";
const scope = (order: PortalOrder, shipment: PortalShipment) => ({
  account_id: accountId.value, order_id: order.order_id, shipment_id: shipment.shipment_id ?? undefined,
});

function invalidateDocument() {
  ++documentRevision;
  documentBusy.value = false;
}
watch([accountId, locale], invalidateDocument, { flush: "sync" });
onMounted(() => window.addEventListener("pagehide", invalidateDocument));
onBeforeUnmount(() => {
  window.removeEventListener("pagehide", invalidateDocument);
  invalidateDocument();
});

function handleError(e: unknown) {
  const failure = e as ApiError;
  if (["authentication_required", "permission_denied", "portal_not_found", "company_inactive"].includes(failure.code)) {
    invalidateDocument();
    accounts.value = null;
    accountId.value = "";
    view.value = null;
    repairs.value = null;
    returned.value = devices.value = null;
    acknowledgedReturn.value = null;
    uncertainReturn.value = null;
    failedRecordRead.value = null;
    search.value = applied.value = "";
    if (failure.code === "authentication_required") {
      signIn.value = true;
      return;
    }
  }
  error.value = failure;
}

async function run(action: () => Promise<void>) {
  if (busy.value) return;
  error.value = null;
  busy.value = true;
  try {
    await action();
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

async function load(page: number) {
  invalidateDocument();
  view.value = await api.portalOrders(accountId.value, page, applied.value);
  returned.value = devices.value = null;
}

async function loadRecords() {
  const account = accountId.value, query = applied.value;
  failedRecordRead.value = null;
  invalidateDocument();
  acknowledgedReturn.value = null;
  uncertainReturn.value = null;
  view.value = repairs.value = null;
  returned.value = devices.value = null;
  if (!account) return;
  // Replace both panels together; a late part of a failed search is not a result.
  try {
    const [nextOrders, nextRepairs] = await Promise.all([
      api.portalOrders(account, 1, query),
      api.portalRepairs(account, 1, query),
    ]);
    view.value = nextOrders;
    repairs.value = nextRepairs;
  } catch (failure) {
    if (!(failure instanceof ApiError) || !(failure.uncertain || failure.status >= 500)
      || failure.code === "authentication_required" || failure.code === "permission_denied") throw failure;
    failedRecordRead.value = { account, query };
  }
}

function canRetryRecords() {
  const failed = failedRecordRead.value;
  return !!failed && failed.account === accountId.value && failed.query === applied.value && failed.query === search.value.trim();
}

const retryRecords = () => run(async () => {
  if (canRetryRecords()) await loadRecords();
});

const start = () => run(async () => {
  accounts.value = (await api.portalAccounts()).accounts;
  accountId.value = accounts.value[0]?.account_id ?? "";
  await loadRecords();
});
onMounted(start);

function savePdf(base64: string, name: string) {
  const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name + ".pdf";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function loadRepairs(page: number) {
  invalidateDocument();
  repairs.value = await api.portalRepairs(accountId.value, page, applied.value);
}
async function downloadDocument(fetchPdf: () => Promise<{ pdf_base64: string }>, name: string) {
  if (busy.value || documentBusy.value || !accountId.value) return;
  const revision = ++documentRevision;
  documentBusy.value = true;
  error.value = null;
  try {
    const result = await fetchPdf();
    if (revision === documentRevision) savePdf(result.pdf_base64, name);
  } catch (e) {
    if (revision === documentRevision) handleError(e);
  } finally {
    if (revision === documentRevision) documentBusy.value = false;
  }
}
const download = (order: PortalOrder, shipment: PortalShipment, kind: "invoice" | "delivery_note") =>
  downloadDocument(() => api.portalDocument(scope(order, shipment), kind),
    (kind === "invoice" ? shipment.invoice : shipment.delivery_note) ?? order.display_code ?? (publicReference(order.reference) || "order"));
const downloadRepair = (repairId: string, invoice: string) =>
  downloadDocument(() => api.portalRepairInvoice(accountId.value, repairId), invoice);
const warranty = (order: PortalOrder, shipment: PortalShipment) => run(async () => {
  const data = await api.portalWarranties(scope(order, shipment));
  devices.value = { delivery: shipment.delivery_note, rows: data.devices };
});
const requestReturn = () => run(async () => {
  if (!returned.value || uncertainReturn.value) return;
  acknowledgedReturn.value = null;
  const { order, shipment, reason } = returned.value;
  const history = order.return_requests.filter(row => row.delivery_note === shipment.delivery_note).map(row => row.request_id);
  const attempt = { account: accountId.value, orderId: order.order_id, delivery: shipment.delivery_note,
    known: history, reason, page: view.value?.page ?? 1 };
  let receipt;
  try {
    receipt = await api.requestPortalReturn({ ...scope(order, shipment), reason });
    if (!receipt?.request_id || !["requested", "authorized"].includes(receipt.status)) {
      throw new ApiError("server", 502, "Missing return request confirmation.");
    }
  } catch (e) {
    if (!(e instanceof ApiError) || (!e.uncertain && e.status < 500)) throw e;
    uncertainReturn.value = attempt;
    returned.value = null;
    return;
  }
  const request = { request_id: receipt.request_id, delivery_note: shipment.delivery_note, status: receipt.status };
  order.return_requests = [...order.return_requests.filter(row => row.request_id !== request.request_id), request];
  returned.value = null;
  acknowledgedReturn.value = { page: view.value?.page ?? 1, delivery: shipment.delivery_note };
});
const activeRequest = (order: PortalOrder, shipment: PortalShipment) => order.return_requests
  .some((request) => request.delivery_note === shipment.delivery_note && ["requested", "authorized", "received"].includes(request.status));
const checkReturn = () => run(async () => {
  const attempt = uncertainReturn.value;
  if (!attempt || accountId.value !== attempt.account) return;
  attempt.locationMissing = false;
  await load(attempt.page);
  if (uncertainReturn.value !== attempt || accountId.value !== attempt.account) return;
  let order = view.value?.orders.find(row => row.order_id === attempt.orderId);
  // Newer orders can move a shipment off the original page. Search the order ID
  // in the same account and only use the result if both the order and delivery match.
  if (!order) {
    const lookup = await api.portalOrders(attempt.account, 1, attempt.orderId);
    if (uncertainReturn.value !== attempt || accountId.value !== attempt.account) return;
    order = lookup.orders.find(row => row.order_id === attempt.orderId);
    if (order?.shipments.some(row => row.delivery_note === attempt.delivery)) {
      applied.value = search.value = attempt.orderId;
      view.value = { ...lookup, orders: [order], has_more: false };
      repairs.value = null;
    } else order = undefined;
  }
  const shipment = order?.shipments.find(row => row.delivery_note === attempt.delivery);
  if (!order || !shipment) {
    attempt.locationMissing = true;
    return;
  }
  if (order.return_requests.some(row => row.delivery_note === attempt.delivery && !attempt.known.includes(row.request_id))) {
    acknowledgedReturn.value = { page: view.value?.page ?? attempt.page, delivery: attempt.delivery };
  } else if (["dispatched", "partially_returned"].includes(shipment.status) && !activeRequest(order, shipment)) {
    returned.value = { order, shipment, reason: attempt.reason, checkedMissing: true };
    await nextTick();
    portalRoot.value?.querySelector<HTMLTextAreaElement>('[data-test="portal-return-reason"]')?.focus();
  }
  uncertainReturn.value = null;
});
const switchAccount = () => { search.value = ""; return searchRecords(); };
const searchRecords = () => run(async () => {
  applied.value = search.value.trim();
  await loadRecords();
});
const signOut = () => run(async () => {
  invalidateDocument();
  await api.logout();
  location.reload();
});
function selectTheme(event: Event) {
  applyTheme((event.target as HTMLSelectElement).value as Theme, document, localStorage, matchMedia("(prefers-color-scheme: dark)").matches);
}
function selectLanguage(event: Event) {
  applyLocale((event.target as HTMLSelectElement).value as Locale, document, localStorage);
}
</script>

<template>
  <div class="portal min-h-screen">
    <main ref="portalRoot" class="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
      <header class="flex flex-wrap items-center justify-between gap-2">
        <h1 class="text-2xl font-semibold">{{ t("portalTitle") }}</h1>
        <div class="flex flex-wrap gap-2">
          <select :aria-label="t('theme')" :value="theme" :class="button" @change="selectTheme">
            <option v-for="th in THEMES" :key="th" :value="th">{{ t("theme" + th[0].toUpperCase() + th.slice(1)) }}</option>
          </select>
          <select :aria-label="t('language')" :value="locale" :class="button"
            @change="selectLanguage">
            <option v-for="language in LOCALES" :key="language.code" :value="language.code">{{ language.label }}</option>
          </select>
          <button v-if="accounts" type="button" :class="button" :disabled="busy" @click="signOut">{{ t("signOut") }}</button>
        </div>
      </header>
      <SignIn v-if="signIn" />
      <p v-if="busy && !view" role="status" :class="card">{{ t("loading") }}</p>
      <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t('errors.' + error.code) }}</p>
      <button v-if="error && !view && !failedRecordRead" type="button" :class="button" :disabled="busy"
        @click="accounts ? searchRecords() : start()">{{ t("retry") }}</button>
      <div v-if="uncertainReturn" :class="[card, 'space-y-2']" data-test="portal-return-uncertain">
        <div role="status">
          <p>{{ t("portalReturnUncertain") }}</p>
          <p v-if="uncertainReturn.locationMissing" data-test="portal-return-location-missing">{{ t("portalReturnLocationMissing") }}</p>
          <p>{{ t("portalReturnShipmentReference") }}: <bdi class="code" dir="ltr">{{ uncertainReturn.delivery }}</bdi></p>
        </div>
        <button type="button" :class="button" :disabled="busy" @click="checkReturn">{{ t("portalReturnRefresh") }}</button>
      </div>
      <div v-if="acknowledgedReturn" :class="[card, 'space-y-2']" data-test="portal-return-confirmed">
        <div role="status">
          <p>{{ t("portalReturnAcknowledged") }}</p>
          <p>{{ t("portalReturnShipmentReference") }}: <bdi class="code" dir="ltr">{{ acknowledgedReturn.delivery }}</bdi></p>
        </div>
        <button type="button" :class="button" :disabled="busy" data-test="portal-return-refresh"
          @click="run(() => load(acknowledgedReturn?.page ?? 1))">{{ t("portalReturnRefresh") }}</button>
      </div>
      <template v-if="accounts">
        <p v-if="!accounts.length" :class="card">{{ t("portalNoAccess") }}</p>
        <label v-else>{{ t("portalAccount") }}
          <select v-model="accountId" :class="input" :disabled="busy" @change="switchAccount">
            <option v-for="account in accounts" :key="account.account_id" :value="account.account_id">{{ account.company }} · {{ account.customer }}</option>
          </select>
        </label>
      </template>
      <form v-if="accountId" @submit.prevent="searchRecords" class="flex flex-wrap gap-2 items-end">
        <label class="grow min-w-0">{{ t("recordSearch") }}<input type="search" class="field" v-model="search" maxlength="140"/></label>
        <button class="action" :disabled="busy">{{ t("manufacturingSearch") }}</button>
      </form>
      <div v-if="failedRecordRead" :class="[card, 'space-y-2']" data-test="portal-records-error">
        <p role="alert">{{ t("portalRecordsReadFailed") }}</p>
        <button v-if="canRetryRecords()" type="button" :class="button" :disabled="busy"
          data-test="portal-records-retry" @click="retryRecords">{{ t("retry") }}</button>
      </div>
      <template v-if="view">
        <SectionLinks v-if="showRepairPage" :sections="['ordersTitle','navRepairs']" />
        <h2 id="ordersTitle" tabindex="-1" class="text-lg font-semibold">{{ t("ordersTitle") }}</h2>
        <p v-if="!view.orders.length" role="status">{{ t(applied ? "portalOrdersNoMatch" : "portalOrdersEmpty") }}</p>
        <ul class="space-y-3">
          <li v-for="order in view.orders" :key="order.order_id" :class="card" data-test="portal-order">
            <p class="font-medium"><bdi class="code" dir="ltr">{{ order.display_code || publicReference(order.reference) }}</bdi>
              <bdi v-if="order.display_code && publicReference(order.reference) && order.reference !== order.display_code" class="code">{{ order.reference }}</bdi> · {{ t("portalOrderState." + order.status) }}</p>
            <p class="mt-2">
              <template v-for="(line, index) in order.lines" :key="index">
                <span v-if="index">, </span><bdi dir="ltr" class="[overflow-wrap:anywhere]">{{ line.sku }} × {{ line.quantity }}</bdi>
              </template>
            </p>
            <ul class="mt-2 space-y-2">
              <li v-for="shipment in order.shipments" :key="shipment.delivery_note" class="border-t border-slate-300 py-2 dark:border-slate-600">
                <p class="code">{{ shipment.delivery_note }}</p>
                <div class="mt-2 flex flex-wrap gap-2">
                  <button type="button" :class="button" :disabled="busy || documentBusy" @click="download(order, shipment, 'delivery_note')">{{ t("portalDownloadDelivery") }}</button>
                  <button v-if="shipment.invoice" type="button" :class="button" :disabled="busy || documentBusy" @click="download(order, shipment, 'invoice')">{{ t("portalDownloadInvoice") }}</button>
                  <button type="button" :class="button" :disabled="busy" @click="warranty(order, shipment)">{{ t("portalWarranty") }}</button>
                  <button v-if="['dispatched', 'partially_returned'].includes(shipment.status) && !activeRequest(order, shipment)" type="button" :class="button" :disabled="busy || !!uncertainReturn"
                    @click="returned = { order, shipment, reason: '' }">{{ t("portalRequestReturn") }}</button>
                </div>
                <div v-if="devices?.delivery === shipment.delivery_note" class="mt-2 text-sm">
                  <p v-if="!devices.rows.length">{{ t("portalNoWarranty") }}</p>
                  <p v-for="row in devices.rows" :key="row.serial"><span class="code">{{ row.serial }}</span> · {{ row.warranty_expiry || t("portalWarrantyMissing") }}</p>
                </div>
                <form v-if="returned?.shipment.delivery_note === shipment.delivery_note" class="mt-2 space-y-2" @submit.prevent="requestReturn">
                  <p v-if="returned.checkedMissing" id="portal-return-draft-help" role="status" data-test="portal-return-draft-restored">
                    {{ t("portalReturnDraftRestored") }}
                  </p>
                  <label>{{ t("portalReturnReason") }}
                    <textarea v-model="returned.reason" data-test="portal-return-reason" :class="input" maxlength="500" required
                      :aria-describedby="returned.checkedMissing ? 'portal-return-draft-help' : undefined"></textarea>
                  </label>
                  <button :class="button" :disabled="busy">{{ t("portalRequestReturn") }}</button>
                </form>
                <p v-for="entry in order.return_requests.filter((request) => request.delivery_note === shipment.delivery_note)" :key="entry.request_id" class="mt-2 text-sm">
                  {{ t("portalRequestReturn") }} · {{ t("portalReturnStatus." + entry.status) }}
                </p>
              </li>
            </ul>
          </li>
        </ul>
        <div class="flex gap-2">
          <button v-if="view.page > 1" type="button" :class="button" :disabled="busy" @click="run(() => load(view!.page - 1))">{{ t("reportPrevious") }}</button>
          <button v-if="view.has_more" type="button" :class="button" :disabled="busy" @click="run(() => load(view!.page + 1))">{{ t("reportNext") }}</button>
        </div>
      </template>
      <section v-if="repairs && showRepairPage" class="space-y-2">
        <h2 id="navRepairs" tabindex="-1" class="text-lg font-semibold">{{ t("navRepairs") }}</h2>
        <p v-if="!repairs.repairs.length" role="status" data-test="portal-repair-page-empty">{{ t("portalRepairPageEmpty") }}</p>
        <ul v-else class="space-y-2">
          <li v-for="repair in repairs.repairs" :key="repair.repair_id" :class="card">
            <p><bdi class="code" dir="ltr">{{ repair.display_code || publicReference(repair.reference) }}</bdi> · {{ repair.device }} · <bdi class="code">{{ repair.serial_number }}</bdi> · {{ t("repairStatus." + repair.status) }}</p>
            <button v-if="repair.invoice" type="button" :class="[button, 'mt-2']" :disabled="busy || documentBusy" @click="downloadRepair(repair.repair_id, repair.invoice)">{{ t("portalDownloadInvoice") }}</button>
          </li>
        </ul>
        <div class="flex gap-2">
          <button v-if="repairs.page > 1" type="button" :class="button" :disabled="busy" @click="run(() => loadRepairs(repairs!.page - 1))">{{ t("reportPrevious") }}</button>
          <button v-if="repairs.has_more" type="button" :class="button" :disabled="busy" @click="run(() => loadRepairs(repairs!.page + 1))">{{ t("reportNext") }}</button>
        </div>
      </section>
    </main>
  </div>
</template>
