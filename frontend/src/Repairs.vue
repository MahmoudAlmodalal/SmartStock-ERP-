<script setup lang="ts">
import { onMounted, ref } from "vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, type ApiError, type BillingDetails, type Product, type Repair, type RepairDetail, type SalesCustomer } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; billingRequired?: boolean }>();
const input = "block min-h-11 w-full rounded border border-slate-500 bg-white px-3 dark:bg-slate-900";
const button = "min-h-11 rounded border border-slate-500 px-3 disabled:opacity-50";
const card = "rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800";
const company = { company_id: props.companyId };
const rows = ref<Awaited<ReturnType<typeof api.repairs>> | null>(null);
const detail = ref<RepairDetail | null>(null);
const customers = ref<SalesCustomer[]>([]);
const products = ref<Product[]>([]);
const shelves = ref<Awaited<ReturnType<typeof api.returnLocations>>["locations"]>([]);
const error = ref<ApiError | null>(null);
const busy = ref(false);
const intake = ref({ customer_id: "", device: "", serial_number: "", intake_condition: "" });
const part = ref({ location_id: "", quantity: 1 });
const selectedPart = ref<SkuSelection | null>(null);
const labor = ref({ minutes: 30, hourly_cost: "" });
const diagnosis = ref("");
const fee = ref("");
const billing = ref<BillingDetails>({ name: "", country: "", buyer_type: "b2c" });
const references = new Map<string, string>();

const nameOf = (id: string) => customers.value.find((customer) => customer.customer_id === id)?.display_name ?? "";
const skuOf = (id: string) => products.value.find((product) => product.product_id === id)?.sku ?? id;

async function run(action: () => Promise<void>) {
  error.value = null;
  busy.value = true;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}

async function withReference<T>(kind: string, body: object, action: (reference: string) => Promise<T>) {
  const key = JSON.stringify([kind, body]);
  const reference = references.get(key) ?? crypto.randomUUID();
  references.set(key, reference);
  const result = await action(reference);
  references.delete(key);
  return result;
}

async function refresh(repairId?: string) {
  rows.value = await api.repairs(props.companyId, rows.value?.page ?? 1);
  if (repairId) detail.value = await api.repairDetail(props.companyId, repairId);
}

onMounted(() => run(async () => {
  const [sales, catalog, locations] = await Promise.all([api.sales(props.companyId), api.products(props.companyId), api.returnLocations(props.companyId)]);
  customers.value = sales.customers;
  products.value = catalog.products;
  shelves.value = locations.locations;
  await refresh();
}));

const receive = () => run(async () => {
  const body = { ...company, ...intake.value };
  const result = await withReference("intake", body, (operation_reference) => api.receiveRepair({ ...body, operation_reference }));
  intake.value = { customer_id: "", device: "", serial_number: "", intake_condition: "" };
  await refresh(result.repair_id);
});
const openRepair = (repair: Repair) => run(async () => {
  detail.value = await api.repairDetail(props.companyId, repair.repair_id);
  diagnosis.value = detail.value.diagnosis ?? "";
  selectedPart.value = null;
  part.value = { location_id: "", quantity: 1 };
  labor.value = { minutes: 30, hourly_cost: "" };
  fee.value = "";
  const customer = customers.value.find((record) => record.customer_id === repair.customer_id);
  billing.value = { name: customer?.display_name ?? "", country: customer?.destination_country ?? "", buyer_type: "b2c" };
});
const advance = (status: Repair["status"]) => run(async () => {
  if (!detail.value) return;
  const repair_id = detail.value.repair_id;
  await api.updateRepair({ ...company, repair_id, status, diagnosis: status === "ready" ? diagnosis.value.trim() : undefined });
  await refresh(repair_id);
});
const addPart = () => run(async () => {
  if (!detail.value || !selectedPart.value) return;
  const body = { ...company, repair_id: detail.value.repair_id, ...part.value, product_id: selectedPart.value.product_id };
  await withReference("part", body, (operation_reference) => api.issueRepairPart({ ...body, operation_reference }));
  await refresh(body.repair_id);
});
const addLabor = () => run(async () => {
  if (!detail.value) return;
  const body = { ...company, repair_id: detail.value.repair_id, minutes: labor.value.minutes, hourly_cost: String(labor.value.hourly_cost) };
  await withReference("labor", body, (operation_reference) => api.recordRepairLabor({ ...body, operation_reference }));
  await refresh(body.repair_id);
});
const invoice = () => run(async () => {
  if (!detail.value) return;
  const repair_id = detail.value.repair_id;
  const { name, buyer_type, country } = billing.value;
  const details = buyer_type === "b2b" ? billing.value : { name, buyer_type, country };
  await api.issueRepairInvoice({ ...company, repair_id, fee: String(fee.value), billing: props.billingRequired ? details : undefined });
  await refresh(repair_id);
});
const print = (repairId: string) => run(async () => {
  const html = await api.printRepairInvoice(props.companyId, repairId);
  const url = URL.createObjectURL(new Blob([html], { type: "text/html" }));
  window.open(url, "_blank", "noopener,noreferrer");
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
const page = (number: number) => run(async () => { rows.value = await api.repairs(props.companyId, number); });
</script>

<template>
  <section class="space-y-4" data-test="repairs">
    <h2 class="text-xl font-semibold">{{ t("navRepairs") }}</h2>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <form :class="[card, 'grid gap-2 sm:grid-cols-2']" @submit.prevent="receive">
      <h3 class="font-medium sm:col-span-2">{{ t("repairIntake") }}</h3>
      <label>{{ t("quoteCustomer") }}
        <select v-model="intake.customer_id" :class="input" required>
          <option value="">–</option>
          <option v-for="customer in customers" :key="customer.customer_id" :value="customer.customer_id">{{ customer.display_name }}</option>
        </select>
      </label>
      <label>{{ t("repairDevice") }}<input v-model="intake.device" :class="input" maxlength="140" required></label>
      <label>{{ t("trackingSerialNumber") }}<input v-model="intake.serial_number" :class="input" maxlength="80" required></label>
      <label>{{ t("repairCondition") }}<textarea v-model="intake.intake_condition" :class="input" maxlength="500" required></textarea></label>
      <button :class="button" :disabled="busy">{{ t("repairIntake") }}</button>
    </form>
    <ul v-if="rows?.repairs.length" :class="[card, 'space-y-2']">
      <li v-for="repair in rows.repairs" :key="repair.repair_id" data-test="repair-row">
        <button type="button" :class="button" :disabled="busy" :aria-pressed="detail?.repair_id === repair.repair_id" @click="openRepair(repair)">
          {{ repair.device }} · <span class="code">{{ repair.serial_number }}</span> · {{ nameOf(repair.customer_id) }} · {{ t("repairStatus." + repair.status) }}
        </button>
      </li>
      <li class="flex gap-2">
        <button v-if="rows.page > 1" type="button" :class="button" :disabled="busy" @click="page(rows.page - 1)">{{ t("reportPrevious") }}</button>
        <button v-if="rows.has_more" type="button" :class="button" :disabled="busy" @click="page(rows.page + 1)">{{ t("reportNext") }}</button>
      </li>
    </ul>
    <article v-if="detail" :class="[card, 'space-y-3']" data-test="repair-detail">
      <h3 class="font-semibold">{{ detail.device }} · <span class="code">{{ detail.serial_number }}</span></h3>
      <p>{{ t("repairStatus." + detail.status) }} · {{ detail.intake_condition }}</p>
      <p v-if="detail.diagnosis">{{ t("repairDiagnosis") }} · {{ detail.diagnosis }}</p>
      <p>{{ t("repairPartsCost") }} {{ detail.parts_cost }} {{ detail.currency }} · {{ t("repairLaborCost") }} {{ detail.labor_cost }} {{ detail.currency }}</p>
      <ul v-if="detail.activities.length" class="space-y-1 text-sm">
        <li v-for="entry in detail.activities" :key="entry.activity_id">
          <template v-if="entry.kind === 'parts'">{{ entry.sku ?? skuOf(entry.product_id) }} × {{ entry.quantity }} · <span class="code">{{ entry.stock_entry }}</span></template>
          <template v-else>{{ t("repairMinutes") }} {{ entry.minutes }} · {{ t("repairHourlyCost") }} {{ entry.hourly_cost }} {{ detail.currency }}</template>
        </li>
      </ul>
      <button v-if="detail.status === 'received'" type="button" :class="button" :disabled="busy" @click="advance('in_repair')">{{ t("repairStart") }}</button>
      <template v-if="detail.status === 'in_repair'">
        <form class="space-y-2" @submit.prevent="addPart">
          <ActiveSkuPicker :key="detail.repair_id" v-model="selectedPart" :company-id="companyId" :products="products"
            search-test="repair-part" select-test="repair-part-product" :input-class="input" :button-class="button" required />
          <div class="flex flex-wrap items-end gap-2">
            <label>{{ t("colShelf") }}
              <select v-model="part.location_id" :class="input" required data-test="repair-part-shelf">
                <option value="">–</option>
                <option v-for="shelf in shelves" :key="shelf.location_id" :value="shelf.location_id">{{ shelf.warehouse_name }} · {{ shelf.location_code }}</option>
              </select>
            </label>
            <label>{{ t("quantity") }}<input v-model.number="part.quantity" type="number" min="1" max="10000" :class="input" required></label>
            <button :class="button" :disabled="busy || !selectedPart">{{ t("repairUsePart") }}</button>
          </div>
        </form>
        <form class="flex flex-wrap items-end gap-2" @submit.prevent="addLabor">
          <label>{{ t("repairMinutes") }}<input v-model.number="labor.minutes" type="number" min="1" max="10080" :class="input" required></label>
          <label>{{ t("repairHourlyCost") }}<input v-model="labor.hourly_cost" type="number" min="0.01" step="0.01" :class="input" required></label>
          <button :class="button" :disabled="busy">{{ t("repairRecordLabor") }}</button>
        </form>
        <form class="space-y-2" @submit.prevent="advance('ready')">
          <label>{{ t("repairDiagnosis") }}<textarea v-model="diagnosis" maxlength="1000" :class="input" required></textarea></label>
          <button :class="button" :disabled="busy">{{ t("repairFinish") }}</button>
        </form>
      </template>
      <button v-if="detail.status === 'ready'" type="button" :class="button" :disabled="busy" @click="advance('returned')">{{ t("repairHandOver") }}</button>
      <button v-if="detail.invoice" type="button" :class="button" :disabled="busy" @click="print(detail.repair_id)">{{ t("invoicePrint") }} · {{ detail.invoice }}</button>
      <form v-else-if="['ready', 'returned'].includes(detail.status)" class="grid gap-2 sm:grid-cols-2" @submit.prevent="invoice">
        <label>{{ t("repairFee") }}<input v-model="fee" type="number" min="0.01" step="0.01" :class="input" required></label>
        <template v-if="billingRequired">
          <label>{{ t("billingName") }}<input v-model="billing.name" :class="input" maxlength="140" required></label>
          <label>{{ t("billingCountry") }}<input v-model="billing.country" :class="input" maxlength="2" minlength="2" required></label>
          <label>{{ t("billingBuyerType") }}
            <select v-model="billing.buyer_type" :class="input">
              <option value="b2c">{{ t("billingConsumer") }}</option>
              <option value="b2b">{{ t("billingBusiness") }}</option>
            </select>
          </label>
          <template v-if="billing.buyer_type === 'b2b'">
            <label>{{ t("billingVatId") }}<input v-model="billing.vat_id" maxlength="25" :class="input"></label>
            <label>{{ t("billingVerification") }}<input v-model="billing.verification_reference" maxlength="140" :class="input"></label>
          </template>
        </template>
        <button :class="button" :disabled="busy">{{ t("invoiceIssue") }}</button>
      </form>
    </article>
  </section>
</template>
