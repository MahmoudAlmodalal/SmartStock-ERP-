<script setup lang="ts">
import ProfitMargin from "./ProfitMargin.vue";
import { lockedRate, profitAccess } from "./profit";
import { computed, inject, ref } from "vue";
import { api, ApiError, type PCPart, type PCWorkspace } from "./api";
import { publicReference } from "./displayCode";
import BuildExceptions from "./BuildExceptions.vue";
import LabelButton from "./LabelButton.vue";
import { formatMoney, t } from "./i18n";
const finished = ref<{sku:string; serial:string}>();
const props = defineProps<{ company:string; caps:string[]; expanded?:boolean }>();
const emit = defineEmits<{ changed:[] }>();
const data = ref<PCWorkspace>(), selected = ref(""), query = ref(""), serial = ref("");
const customer = ref(""), device = ref("");
let attempt: {company_id:string;customer_id:string;product_id:string;operation_ref:string} | undefined;
function create() {
  if (!customer.value || !device.value) return;
  return run(async () => {
    if (!attempt || attempt.customer_id !== customer.value || attempt.product_id !== device.value)
      attempt = {company_id:props.company,customer_id:customer.value,product_id:device.value,operation_ref:crypto.randomUUID()};
    const result = await api.createPCOrder(attempt);
    selected.value = result.order_id;
    parts.value = [];
    attempt = undefined;
    customer.value = device.value = "";
  });
}
const parts = ref<PCPart[]>([]), busy = ref(false), message = ref(""), error = ref("");
const order = computed(() => data.value?.orders.find(o => o.order_id === selected.value));
const products = computed(() => data.value?.products ?? []);
const matches = computed(() => products.value.filter(p => p.sku !== order.value?.sku &&
  (p.sku + " " + p.name).toLowerCase().includes(query.value.toLowerCase())).slice(0,20));
function add(product_id:string) {
  const existing = parts.value.find(p => p.product_id === product_id);
  if (existing) existing.quantity++;
  else parts.value.push({ product_id, quantity:1 });
  query.value = "";
}
const rows = computed(() => parts.value.map(p => ({ part:p, product:products.value.find(x => x.product_id === p.product_id) })));
const allowed = inject(profitAccess, undefined);
const total = computed(() => rows.value.every(r => r.product?.cost != null)
  ? rows.value.reduce((n,r) => n + Number(r.product?.cost) * r.part.quantity,0) : null);
function select() {
  finished.value = undefined;
  parts.value = (order.value?.components ?? []).map(p => ({...p}));
  serial.value = query.value = message.value = error.value = "";
}
async function refresh() {
  data.value = await api.pcWorkspace(props.company);
  if (!order.value) selected.value = "";
}
async function run(action:()=>Promise<unknown>, changed=true) {
  if (busy.value) return;
  busy.value = true;
  error.value = message.value = "";
  try {
    await action();
    if (changed) { emit("changed"); await refresh(); }
  } catch (e) { error.value = e instanceof ApiError ? t("errors."+e.code) : t("loadFailed"); }
  finally { busy.value = false; }
}
function load() { return run(async () => { await refresh(); select(); },false); }
function submit(save_only:boolean) {
  return run(async () => {
    const res = await api.assembleOrder({company_id:props.company,order_id:selected.value,components:parts.value,save_only});
    if (res.shortages.length) error.value = t("orderMissing")+" · "+res.shortages.map(s => (res.skus?.[s.item_code] ?? s.item_code)+" × "+s.missing).join(", ");
    else message.value = save_only ? t("pcSaved") : res.work_order ?? "";
  });
}
function printParts(workOrder:string) {
  return run(async () => {
    const html = await api.printBuildPickList(props.company, workOrder);
    const url = URL.createObjectURL(new Blob([html], {type:"text/html"}));
    window.open(url, "_blank", "noopener,noreferrer");
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }, false);
}
function finish() {
  const build = order.value?.build;
  const sku = order.value?.sku;
  if (!build || !serial.value || !sku) return;
  return run(async () => {
    const result = await api.completeBuild({company_id:props.company,work_order:build.work_order,operation_reference:crypto.randomUUID(),device_serial:serial.value});
    if (result?.device_serial) finished.value = {sku, serial:result.device_serial};
    message.value = t("pcDone")+" · "+(result?.device_serial ?? serial.value);
  });
}
</script>
<template>
  <details :open="expanded" class="panel space-y-3" data-test="pc-builder" @toggle="($event.target as HTMLDetailsElement).open && load()">
    <summary class="cursor-pointer font-semibold">{{ t("pcTitle") }}</summary>
    <form v-if="data && caps.includes('configure_pc')" class="flex flex-wrap items-end gap-2" @submit.prevent="create">
      <label>{{ t("quoteCustomer") }}
        <select class="field" v-model="customer" required>
          <option value="">—</option>
          <option v-for="c in data.customers" :key="c.name" :value="c.name">{{ c.display_name }}</option>
        </select>
      </label>
      <label>PC · SKU
        <select class="field" v-model="device" required>
          <option value="">—</option>
          <option v-for="p in data.devices" :key="p.product_id" :value="p.product_id">{{ p.sku }} · {{ p.price }} {{ data.base }}</option>
        </select>
      </label>
      <button class="action" :disabled="busy || !customer || !device">{{ t("newDirect") }}</button>
    </form>
    <div class="flex flex-wrap items-end gap-2">
      <label>{{ t("pcOrders") }}
        <select v-model="selected" :disabled="busy" class="field" data-test="pc-order" @change="select">
          <option value="">—</option>
          <option v-for="o in data?.orders" :key="o.order_id" :value="o.order_id">{{ o.display_code || publicReference(o.reference) }} · {{ o.sku }} {{ o.customer }}</option>
        </select>
      </label>
      <button class="action" :disabled="busy" @click="load">{{ t("ordersRefreshRetry") }}</button>
    </div>
    <p v-if="data && !data.orders.length">{{ t("ordersFilterEmpty") }}</p>
    <p v-if="error" role="alert" class="text-red-700 dark:text-red-300">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <LabelButton v-if="finished" :title="finished.sku" :value="finished.serial" show-value />
    <fieldset v-if="order && !order.build && caps.includes('configure_pc')" class="space-y-3" :disabled="busy">
      <p v-if="order.price">{{ t("pcPrice") }} · <bdi>{{ order.price }} {{ order.currency || data?.base }}</bdi></p>
      <label>{{ t("pcAdd") }} <input v-model.trim="query" class="field" data-test="pc-search" :placeholder="t('productPlaceholder')"></label>
      <div v-if="query" class="flex flex-wrap gap-2">
        <button v-for="p in matches" :key="p.product_id" class="action" @click="add(p.product_id)">+ <bdi>{{ p.sku }} · {{ p.name }} · {{ p.available }}</bdi></button>
      </div>
      <div v-for="{part,product} in rows" :key="part.product_id" class="flex flex-wrap items-center gap-3 border-b pb-2">
        <bdi>{{ product?.sku ?? part.product_id }} · {{ product?.name }}</bdi>
        <input v-model.number="part.quantity" type="number" min="1" max="1000" class="field max-w-24" :aria-label="t('quantity')">
        {{ t("pcFree") }} {{ product?.available ?? 0 }}
        <strong v-if="part.quantity > (product?.available ?? 0)" class="text-red-700 dark:text-red-300">{{ t("orderMissing") }} {{ part.quantity - (product?.available ?? 0) }}</strong>
        <button class="action" :aria-label="t('pcRemove')" @click="parts=parts.filter(p=>p!==part)">×</button>
      </div>
      <p v-if="allowed && parts.length && total !== null">{{ t("pcCost") }} · <bdi>{{ formatMoney(total) }} {{ data?.base }}</bdi></p>
      <ProfitMargin v-if="allowed && data" :input="{
        currency: order.currency || data.base, net: order.price, rate: lockedRate(order, data.base),
        lines: rows.map(r => ({quantity: r.part.quantity, cost: r.product?.cost})),
      }" />
      <div class="flex gap-2">
        <button class="action" :disabled="!parts.length" @click="submit(true)">{{ t("save") }}</button>
        <button class="action" data-test="pc-release" :disabled="!parts.length" @click="submit(false)">{{ t("orderAssemble") }}</button>
      </div>
    </fieldset>
    <template v-if="order?.build && caps.includes('assemble_pc')">
      <button class="action" data-test="pc-print" :disabled="busy" @click="printParts(order.build.work_order)">{{ t("buildPrint") }}</button>
      <BuildExceptions :key="order.build.work_order+order.build.status" :company-id="company" :build="order.build" :run="run" :busy="busy" />
      <form v-if="order.build.status==='picked'" class="flex flex-wrap gap-2" @submit.prevent="finish">
        <input v-model.trim="serial" dir="ltr" class="field" :placeholder="t('trackingSerialNumber')" :aria-label="t('trackingSerialNumber')" required>
        <button :disabled="busy" class="action">{{ t("buildComplete") }}</button>
      </form>
    </template>
  </details>
</template>
