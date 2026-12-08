<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api, ApiError, type ImportResult, type Order, type PickLine } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const orders = ref<Order[]>([]);
const error = ref<ApiError | null>(null);
const busy = ref(false);
const loaded = ref(false);
const seller = ref("");
const marketplace = ref("");
const fileText = ref("");
const result = ref<ImportResult | null>(null);
const picklist = ref<{ order_id: string; lines: PickLine[] } | null>(null);

const input = "mt-1 block w-full min-h-11 rounded border border-slate-500 bg-white px-3 text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:bg-slate-800 dark:text-slate-100";
const button = "min-h-11 rounded px-3 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50";
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";
const STATUS: Record<string, string> = { imported: "statusImported", confirmed: "statusConfirmed", shortage: "statusShortage", picked: "statusPicked", return_pending: "statusReturnPending", dispatched: "statusDispatched", cancelled: "statusCancelled" };
const MARK: Record<string, string> = { imported: "• ", confirmed: "✓ ", shortage: "! ", picked: "✓ ", return_pending: "! ", dispatched: "✓ ", cancelled: "– " };

async function load() {
  try {
    orders.value = (await api.orders(props.companyId)).orders;
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    loaded.value = true;
  }
}

async function run(action: () => Promise<unknown>) {
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
    await load();
  }
}

const send = (dry: boolean) =>
  run(async () => {
    result.value = await api.importOrders({
      company_id: props.companyId, seller_account: seller.value.trim(), marketplace: marketplace.value.trim(), file_text: fileText.value, dry_run: dry ? "1" : "0",
    });
    if (!dry) fileText.value = "";
  });
const confirm = (o: Order) => run(() => api.confirmOrder({ company_id: props.companyId, order_id: o.order_id }));
const cancel = (o: Order) => run(() => api.cancelOrder({ company_id: props.companyId, order_id: o.order_id }));
const showPickList = async (o: Order) => {
  error.value = null;
  try {
    picklist.value = picklist.value?.order_id === o.order_id ? null : { order_id: o.order_id, lines: (await api.pickList(props.companyId, o.order_id)).lines };
  } catch (e) {
    error.value = e as ApiError;
  }
};
const pick = (o: Order) => run(async () => { await api.confirmPick({ company_id: props.companyId, order_id: o.order_id }); picklist.value = null; });
const dispatch = (o: Order) => run(() => api.dispatchOrder({ company_id: props.companyId, order_id: o.order_id }));
const giveBack = (o: Order) => run(() => api.confirmReturn({ company_id: props.companyId, order_id: o.order_id }));
onMounted(load);
</script>

<template>
  <section class="space-y-6" data-test="orders">
    <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="orders-error">✕ {{ t("errors." + error.code) }}</div>

    <template v-if="loaded && !(error && error.code === 'permission_denied')">
      <form novalidate :class="[card, 'space-y-3']" @submit.prevent="send(false)">
        <h2 class="text-lg font-semibold">{{ t("importTitle") }}</h2>
        <label class="block"><span class="font-medium">{{ t("importSeller") }}</span><input v-model="seller" autocomplete="off" :class="input" data-test="import-seller" /></label>
        <label class="block"><span class="font-medium">{{ t("importMarketplace") }}</span><input v-model="marketplace" autocomplete="off" :class="input" data-test="import-marketplace" /></label>
        <label class="block"><span class="font-medium">{{ t("importFile") }}</span><textarea v-model="fileText" rows="5" spellcheck="false" :class="[input, 'font-mono text-sm']" data-test="import-file"></textarea></label>
        <div class="flex gap-2">
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || !fileText.trim()" data-test="import-preview" @click="send(true)">{{ t("importPreview") }}</button>
          <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !fileText.trim()" data-test="import-run">{{ t("importRun") }}</button>
        </div>
        <div v-if="result" role="status" class="rounded border border-slate-400 p-3 text-sm" data-test="import-result">
          <p class="font-medium">{{ result.dry_run ? t("importPreviewNote") : t("importDoneNote") }}</p>
          <p><span data-test="import-new">{{ t("importNew") }}: {{ result.orders_new }}</span> · <span data-test="import-dup">{{ t("importDuplicate") }}: {{ result.orders_duplicate }}</span> · <span data-test="import-review">{{ t("importReview") }}: {{ result.orders_review }}</span></p>
          <ul v-if="result.problems.length" class="mt-2 list-disc ps-5">
            <li v-for="(p, i) in result.problems" :key="i" data-test="import-problem">{{ t("importRow") }} {{ p.row }}: <span class="code">{{ p.reason }}</span> {{ p.detail }}</li>
          </ul>
        </div>
      </form>

      <div :class="card">
        <h2 class="mb-3 text-xl font-semibold">{{ t("ordersTitle") }}</h2>
        <p v-if="!orders.length" data-test="orders-empty">{{ t("ordersEmpty") }}</p>
        <ul class="space-y-3">
          <li v-for="o in orders" :key="o.order_id" class="rounded border border-slate-300 p-3 text-sm dark:border-slate-600" data-test="order">
            <div class="flex flex-wrap items-center gap-3">
              <span class="code" data-test="order-ref">{{ o.external_order_id }}</span>
              <span>{{ o.seller_account }} · {{ o.marketplace }}</span>
              <span class="font-medium" :data-status="o.status" data-test="order-status">{{ MARK[o.status] }}{{ t(STATUS[o.status] ?? "statusImported") }}</span>
              <span class="ms-auto whitespace-nowrap">
                <button v-if="o.status === 'imported' || o.status === 'shortage'" type="button" :class="[button, 'me-1 bg-blue-700 text-white']" :disabled="busy" data-test="order-confirm" @click="confirm(o)">{{ t("orderConfirm") }}</button>
                <button v-if="o.status === 'confirmed'" type="button" :class="[button, 'me-1 border border-slate-500']" :disabled="busy" data-test="order-picklist" @click="showPickList(o)">{{ t("orderPickList") }}</button>
                <button v-if="o.status === 'confirmed'" type="button" :class="[button, 'me-1 bg-blue-700 text-white']" :disabled="busy" data-test="order-pick" @click="pick(o)">{{ t("orderPick") }}</button>
                <button v-if="o.status === 'picked'" type="button" :class="[button, 'me-1 bg-blue-700 text-white']" :disabled="busy" data-test="order-dispatch" @click="dispatch(o)">{{ t("orderDispatch") }}</button>
                <button v-if="o.status === 'return_pending'" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="busy" data-test="order-return" @click="giveBack(o)">{{ t("orderConfirmReturn") }}</button>
                <button v-if="['imported', 'shortage', 'confirmed', 'picked'].includes(o.status)" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="order-cancel" @click="cancel(o)">{{ t("orderCancel") }}</button>
              </span>
            </div>
            <ul class="mt-2">
              <li v-for="l in o.lines" :key="l.seller_sku"><span class="code">{{ l.seller_sku }}</span> × {{ l.quantity }}</li>
            </ul>
            <table v-if="picklist?.order_id === o.order_id" class="mt-2 text-sm" data-test="picklist">
              <tr v-for="l in picklist.lines" :key="l.sku + l.location_code"><td class="pe-3"><span class="code">{{ l.location_code }}</span></td><td class="pe-3"><span class="code">{{ l.sku }}</span></td><td class="pe-3">{{ l.name }}</td><td>× {{ l.quantity }}</td></tr>
            </table>
            <p v-for="s in o.shortages" :key="s.seller_sku" class="mt-1 text-red-900 dark:text-red-300" data-test="order-shortage">! {{ t("orderMissing") }}: <span class="code">{{ s.seller_sku }}</span> × {{ s.missing }}</p>
          </li>
        </ul>
      </div>
    </template>
    <p v-else-if="loaded" data-test="orders-denied">{{ t("noOrdersAccess") }}</p>
  </section>
</template>
