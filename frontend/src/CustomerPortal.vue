<script setup lang="ts">
import { publicReference } from "./displayCode";
import { onMounted, ref } from "vue";
import { api, type ApiError, type PortalAccount, type PortalOrder, type PortalShipment } from "./api";
import { applyLocale, locale, LOCALES, t, type Locale } from "./i18n";
import SectionLinks from "./SectionLinks.vue";
import { applyTheme, theme, THEMES, type Theme } from "./theme";
import SignIn from "./SignIn.vue";

const accounts = ref<PortalAccount[] | null>(null);
const search = ref("");
const applied = ref("");
const accountId = ref("");
const view = ref<Awaited<ReturnType<typeof api.portalOrders>> | null>(null);
const repairs = ref<Awaited<ReturnType<typeof api.portalRepairs>> | null>(null);
const returned = ref<{ order: PortalOrder; shipment: PortalShipment; reason: string } | null>(null);
const devices = ref<{ delivery: string; rows: Awaited<ReturnType<typeof api.portalWarranties>>["devices"] } | null>(null);
const error = ref<ApiError | null>(null);
const signIn = ref(false);
const busy = ref(false);
const button = "action";
const input = "field";
const card = "panel";
const scope = (order: PortalOrder, shipment: PortalShipment) => ({
  account_id: accountId.value, order_id: order.order_id, shipment_id: shipment.shipment_id ?? undefined,
});

async function run(action: () => Promise<void>) {
  if (busy.value) return;
  error.value = null;
  busy.value = true;
  try {
    await action();
  } catch (e) {
    const failure = e as ApiError;
    if (failure.code === "authentication_required") {
      accounts.value = null;
      accountId.value = "";
      returned.value = devices.value = null;
      view.value = null;
      repairs.value = null;
      signIn.value = true;
    } else error.value = failure;
  } finally {
    busy.value = false;
  }
}

async function load(page = 1) {
  view.value = await api.portalOrders(accountId.value, page, applied.value);
  returned.value = devices.value = null;
}

async function loadAccount() {
  // Commit these together so a late reply after one request fails cannot
  // replace a different account's results on the next search.
  const [orders, service] = await Promise.all([
    api.portalOrders(accountId.value, 1, applied.value),
    api.portalRepairs(accountId.value, 1, applied.value),
  ]);
  view.value = orders;
  repairs.value = service;
}

const start = () => run(async () => {
  accounts.value = (await api.portalAccounts()).accounts;
  accountId.value = accounts.value[0]?.account_id ?? "";
  if (accountId.value) await loadAccount();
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
  repairs.value = await api.portalRepairs(accountId.value, page, applied.value);
}
const download = (order: PortalOrder, shipment: PortalShipment, kind: "invoice" | "delivery_note") => run(async () => {
  const result = await api.portalDocument(scope(order, shipment), kind);
  savePdf(result.pdf_base64, (kind === "invoice" ? shipment.invoice : shipment.delivery_note) ?? order.display_code ?? (publicReference(order.reference) || "order"));
});
const downloadRepair = (repairId: string, invoice: string) => run(async () => {
  const result = await api.portalRepairInvoice(accountId.value, repairId);
  savePdf(result.pdf_base64, invoice);
});
const warranty = (order: PortalOrder, shipment: PortalShipment) => run(async () => {
  const data = await api.portalWarranties(scope(order, shipment));
  devices.value = { delivery: shipment.delivery_note, rows: data.devices };
});
const requestReturn = () => run(async () => {
  if (!returned.value) return;
  const { order, shipment, reason } = returned.value;
  await api.requestPortalReturn({ ...scope(order, shipment), reason });
  await load(view.value?.page ?? 1);
});
const activeRequest = (order: PortalOrder, shipment: PortalShipment) => order.return_requests
  .some((request) => request.delivery_note === shipment.delivery_note && ["requested", "authorized", "received"].includes(request.status));
const switchAccount = () => { search.value = ""; return searchRecords(); };
const searchRecords = () => run(async () => {
  applied.value = search.value.trim();
  view.value = null;
  returned.value = null;
  devices.value = null;
  repairs.value = null;
  await loadAccount();
});
const signOut = () => run(async () => {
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
    <main class="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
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
      <div v-if="error" role="alert" class="text-red-800 dark:text-red-300">
        {{ t('errors.' + error.code) }}
        <button v-if="!view" type="button" :class="button" :disabled="busy"
          @click="accounts ? searchRecords() : start()">{{ t("retry") }}</button>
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
      <template v-if="view">
        <SectionLinks v-if="repairs?.repairs.length" :sections="['ordersTitle','navRepairs']" />
        <h2 id="ordersTitle" tabindex="-1" class="text-lg font-semibold">{{ t("ordersTitle") }}</h2>
        <p v-if="!view.orders.length" role="status">{{ t(applied ? "portalOrdersNoMatch" : "portalOrdersEmpty") }}</p>
        <ul class="space-y-3">
          <li v-for="order in view.orders" :key="order.order_id" :class="card" data-test="portal-order">
            <p class="font-medium"><bdi class="code" dir="ltr">{{ order.display_code || publicReference(order.reference) }}</bdi>
              <bdi v-if="order.display_code && publicReference(order.reference) && order.reference !== order.display_code" class="code">{{ order.reference }}</bdi> · {{ t("portalOrderState." + order.status) }}</p>
            <p class="mt-2">{{ order.lines.map((line) => line.sku + " × " + line.quantity).join(", ") }}</p>
            <ul class="mt-2 space-y-2">
              <li v-for="shipment in order.shipments" :key="shipment.delivery_note" class="border-t border-slate-300 py-2 dark:border-slate-600">
                <p class="code">{{ shipment.delivery_note }}</p>
                <div class="mt-2 flex flex-wrap gap-2">
                  <button type="button" :class="button" :disabled="busy" @click="download(order, shipment, 'delivery_note')">{{ t("portalDownloadDelivery") }}</button>
                  <button v-if="shipment.invoice" type="button" :class="button" :disabled="busy" @click="download(order, shipment, 'invoice')">{{ t("portalDownloadInvoice") }}</button>
                  <button type="button" :class="button" :disabled="busy" @click="warranty(order, shipment)">{{ t("portalWarranty") }}</button>
                  <button v-if="['dispatched', 'partially_returned'].includes(shipment.status) && !activeRequest(order, shipment)" type="button" :class="button" :disabled="busy"
                    @click="returned = { order, shipment, reason: '' }">{{ t("portalRequestReturn") }}</button>
                </div>
                <div v-if="devices?.delivery === shipment.delivery_note" class="mt-2 text-sm">
                  <p v-if="!devices.rows.length">{{ t("portalNoWarranty") }}</p>
                  <p v-for="row in devices.rows" :key="row.serial"><span class="code">{{ row.serial }}</span> · {{ row.warranty_expiry || t("portalWarrantyMissing") }}</p>
                </div>
                <form v-if="returned?.shipment.delivery_note === shipment.delivery_note" class="mt-2 space-y-2" @submit.prevent="requestReturn">
                  <label>{{ t("portalReturnReason") }}<textarea v-model="returned.reason" :class="input" maxlength="500" required></textarea></label>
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
      <section v-if="repairs?.repairs.length" class="space-y-2">
        <h2 id="navRepairs" tabindex="-1" class="text-lg font-semibold">{{ t("navRepairs") }}</h2>
        <ul class="space-y-2">
          <li v-for="repair in repairs.repairs" :key="repair.repair_id" :class="card">
            <p><bdi class="code" dir="ltr">{{ repair.display_code || publicReference(repair.reference) }}</bdi> · {{ repair.device }} · <bdi class="code">{{ repair.serial_number }}</bdi> · {{ t("repairStatus." + repair.status) }}</p>
            <button v-if="repair.invoice" type="button" :class="[button, 'mt-2']" :disabled="busy" @click="downloadRepair(repair.repair_id, repair.invoice)">{{ t("portalDownloadInvoice") }}</button>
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
