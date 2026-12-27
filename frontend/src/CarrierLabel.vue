<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, ApiError, type CarrierLabel } from "./api";
import { t } from "./i18n";
import { carrierMeasurement, carrierParcel, type ParcelField } from "./carrier-measurement";

const props = defineProps<{ companyId: string; orderId: string; shipmentId?: string; input: string; button: string }>();
const scope = { company_id: props.companyId, order_id: props.orderId, shipment_id: props.shipmentId };
const busy = ref(false);
const statusNeeded = ref(false);
const purchaseUnclear = ref(false);
const quoteStatusNeeded = ref(false);
const quoteReadback = ref<"saved" | "empty" | null>(null);
const error = ref<ApiError | null>(null);
const carriers = ref<string[]>([]);
const label = ref<CarrierLabel | null>(null);
const carrier = ref("");
const testMode = ref(false);
const openedQuote = ref(false);
const labelUrl = ref("");
const transaction = ref("");
const recipient = ref<Record<string, string>>({ name: "", company: "", street1: "", street2: "", zip: "", city: "", state: "", country: "", phone: "", email: "" });
const parcel = ref<Record<ParcelField, string>>({ weight: "", length: "", width: "", height: "" });
const normalizedParcel = computed(() => carrierParcel(parcel.value));

async function run(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}

const labelStates = ["quoted", "requesting", "needs_review", "rejected", "ready"];
const readStatus = () => run(async () => {
  const recoveringQuote = quoteStatusNeeded.value;
  statusNeeded.value = true;
  label.value = null;
  labelUrl.value = "";
  openedQuote.value = false;
  const result = await api.carrierLabel(scope);
  if (!Array.isArray(result?.carriers) || typeof result.test_mode !== "boolean"
    || (result.label !== null && !labelStates.includes(result.label?.status))) {
    throw new ApiError("server", 502, "Missing carrier label status.");
  }
  carriers.value = result.carriers;
  label.value = result.label;
  testMode.value = result.test_mode;
  carrier.value = result.label?.carrier ?? result.carriers[0] ?? "";
  openedQuote.value = !result.label;
  transaction.value = "";
  statusNeeded.value = purchaseUnclear.value = quoteStatusNeeded.value = false;
  quoteReadback.value = recoveringQuote
    ? result.label?.status === "quoted" ? "saved" : result.label === null ? "empty" : null
    : null;
});
onMounted(readStatus);

const quote = () => run(async () => {
  const dimensions = normalizedParcel.value;
  if (statusNeeded.value || !openedQuote.value || !dimensions) return;
  quoteReadback.value = null;
  const requestedCarrier = carrier.value;
  try {
    const result = await api.quoteCarrierLabel({ ...scope, carrier: requestedCarrier, recipient: recipient.value, parcel: dimensions });
    if (result?.status !== "quoted" || result.carrier !== requestedCarrier || !result.rate_id?.trim()) {
      throw new ApiError("server", 502, "Missing shipping quote outcome.");
    }
    label.value = result;
    openedQuote.value = false;
  } catch (e) {
    if (!(e instanceof ApiError) || e.uncertain || e.status >= 500 || e.code === "carrier_review") {
      label.value = null;
      openedQuote.value = false;
      statusNeeded.value = quoteStatusNeeded.value = true;
    }
    throw e;
  }
});
const purchase = () => run(async () => {
  if (statusNeeded.value || openedQuote.value || label.value?.status !== "quoted" || label.value.quote_expired) return;
  const rate = label.value.rate_id;
  quoteReadback.value = null;
  try {
    const result = await api.purchaseCarrierLabel({ ...scope, rate_id: rate });
    if (result?.rate_id !== rate || !labelStates.includes(result.status) || result.status === "quoted") {
      throw new ApiError("server", 502, "Missing carrier purchase outcome.");
    }
    label.value = result;
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && e.code === "carrier_quote_expired" && label.value?.rate_id === rate) {
      label.value = { ...label.value, quote_expired: true };
      return;
    }
    label.value = null;
    openedQuote.value = false;
    statusNeeded.value = true;
    purchaseUnclear.value = !(e instanceof ApiError) || e.uncertain || e.status >= 500;
    throw e;
  }
});
const reconcile = () => run(async () => {
  const result = await api.reconcileCarrierLabel({ ...scope, transaction_id: transaction.value.trim() || undefined });
  label.value = result;
  labelUrl.value = result.label_url ?? "";
});
</script>

<template>
  <div class="mt-3 space-y-2 border-t border-slate-300 pt-3 dark:border-slate-600" data-test="carrier-label">
    <p v-if="testMode">{{ t("carrierTestMode") }}</p>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <p v-if="quoteStatusNeeded" role="status" data-test="carrier-quote-check">{{ t("carrierQuoteCheck") }}</p>
    <p v-else-if="quoteReadback" role="status" data-test="carrier-quote-readback">
      {{ t(quoteReadback === "saved" ? "carrierQuoteCurrent" : "carrierQuoteNotSaved") }}
    </p>
    <p v-if="purchaseUnclear" role="status" data-test="carrier-purchase-unclear">{{ t("carrierPurchaseUnclear") }}</p>
    <button v-if="statusNeeded || label?.status === 'requesting' || label?.status === 'needs_review'" type="button"
      :class="[button, 'border border-slate-500']" :disabled="busy" data-test="carrier-status-refresh" @click="readStatus">{{ t("carrierRefreshStatus") }}</button>
    <p v-if="!busy && !carriers.length && !label && !error">{{ t("carrierUnavailable") }}</p>
    <div v-if="label" aria-live="polite" class="space-y-2">
      <p>{{ label.carrier }} · {{ label.service }} · {{ label.amount }} {{ label.currency }} · {{ t("carrierStatus." + label.status) }}</p>
      <p v-if="label.tracking_number">{{ t("carrierTracking") }} <span class="code">{{ label.tracking_number }}</span></p>
      <p v-if="label.status === 'quoted' && label.quote_expired && !openedQuote" role="status"
        data-test="carrier-quote-expired">{{ t("errors.carrier_quote_expired") }}</p>
      <button v-if="label.status === 'quoted' && !label.quote_expired && !openedQuote" type="button" :class="[button, 'me-1 bg-blue-700 text-white']" :disabled="busy" data-test="carrier-purchase" @click="purchase">{{ t("carrierPurchase") }}</button>
      <button v-if="['quoted', 'rejected'].includes(label.status) && !openedQuote" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="carrier-new-quote" @click="openedQuote = true; quoteReadback = null">{{ t("carrierNewQuote") }}</button>
      <div v-if="['needs_review', 'requesting'].includes(label.status)" class="space-y-2">
        <p>{{ t("carrierCheckReference") }} <span class="code">{{ label.reference }}</span></p>
        <label v-if="!label.transaction_id">{{ t("carrierTransaction") }}<input v-model="transaction" maxlength="32" :class="input"></label>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy || (!label.transaction_id && !transaction.trim())" @click="reconcile">{{ t("carrierCheck") }}</button>
      </div>
      <template v-if="label.status === 'ready'">
        <a v-if="labelUrl" :href="labelUrl" target="_blank" rel="noopener noreferrer" class="inline-flex items-center underline">{{ t("carrierOpen") }}</a>
        <button v-else type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="reconcile">{{ t("carrierLoadPdf") }}</button>
      </template>
    </div>
    <form v-if="openedQuote && carriers.length" class="grid gap-2 sm:grid-cols-2" @submit.prevent="quote">
      <label class="sm:col-span-2">{{ t("carrierName") }}
        <select v-model="carrier" :class="input" required>
          <option v-for="option in carriers" :key="option">{{ option }}</option>
        </select>
      </label>
      <label v-for="(_value, field) in recipient" :key="field">{{ t("carrierAddress." + field) }}
        <input v-model="recipient[field]" :class="input" :maxlength="field === 'country' ? 2 : 140"
          :required="['name', 'street1', 'zip', 'city', 'country'].includes(field)">
      </label>
      <label v-for="(_value, field) in parcel" :key="field">{{ t("carrierParcel." + field) }}
        <input v-model="parcel[field]" :class="input" inputmode="decimal" dir="ltr" maxlength="16"
          :aria-invalid="!!parcel[field].trim() && carrierMeasurement(parcel[field], field) === null"
          :data-test="'carrier-measurement-' + field" required>
      </label>
      <p v-if="Object.entries(parcel).some(([field, raw]) => raw.trim() && carrierMeasurement(raw, field as ParcelField) === null)"
        class="text-sm text-red-800 dark:text-red-300 sm:col-span-2">{{ t("carrierInvalidParcel") }}</p>
      <button :class="[button, 'bg-blue-700 text-white']" :disabled="busy || !normalizedParcel" data-test="carrier-quote">{{ t("carrierQuote") }}</button>
    </form>
  </div>
</template>
