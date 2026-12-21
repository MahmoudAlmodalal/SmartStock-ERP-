<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type SupplierPriceProposalRequest, type SupplierPriceSnapshot } from "./api";
import { t } from "./i18n";
import { agreedRateFromKeypad, isUnitRate, loadPriceProposal, priceProposalKey } from "./supplier-price-proposal";

const props = defineProps<{ companyId: string; userLogin: string; orderId: string; productId: string; sku: string; input: string; button: string }>();
const emit = defineEmits<{ close: [] }>();
const key = priceProposalKey(props.companyId, props.userLogin, props.orderId, props.productId);
const readPending = () => loadPriceProposal(key, props.companyId, props.orderId, props.productId);
const pending = ref(readPending());
const snapshot = ref<SupplierPriceSnapshot | null>(null);
const proposedRate = ref("");
const normalizedRate = computed(() => agreedRateFromKeypad(proposedRate.value));
const reason = ref("");
const error = ref<"read" | "write" | "changed" | "storage" | null>(null);
const loading = ref(false);
const saving = ref(false);
const saved = ref("");
const alreadyApproved = ref(false);
let lifetime = 0;
onBeforeUnmount(() => { ++lifetime; });

async function load() {
  if (pending.value || saving.value || loading.value) return;
  const id = ++lifetime;
  error.value = null;
  loading.value = true;
  snapshot.value = null;
  try {
    const result = await api.supplierOutstandingPrice(props.companyId, props.orderId, props.productId);
    if (id !== lifetime) return;
    if (result?.order_id !== props.orderId || result.product_id !== props.productId || !/^[A-Z]{3}$/.test(result.currency)
      || !Number.isSafeInteger(result.open_units) || result.open_units <= 0 || !Number.isSafeInteger(result.price_revision)
      || result.price_revision <= 0 || !isUnitRate(result.unit_rate)) throw new Error("Invalid price snapshot");
    snapshot.value = result;
    if (typeof result.pending_proposal_id === "string" && result.pending_proposal_id) saved.value = result.pending_proposal_id;
  } catch {
    if (id === lifetime) error.value = "read";
  } finally { if (id === lifetime) loading.value = false; }
}
onMounted(load);

const maySubmit = computed(() => !!snapshot.value && !loading.value && !pending.value && !saving.value && !saved.value
  && normalizedRate.value !== null && Number(normalizedRate.value) !== Number(snapshot.value.unit_rate)
  && reason.value.trim().length > 0 && reason.value.trim().length <= 280);

function clearAttempt(request: SupplierPriceProposalRequest) {
  pending.value = null;
  try {
    if (readPending()?.operation_reference === request.operation_reference) sessionStorage.removeItem(key);
  } catch { /* An exact retry remains safe if storage cleanup fails. */ }
}

async function send(request: SupplierPriceProposalRequest, retry: boolean) {
  if (saving.value) return;
  const id = lifetime;
  saving.value = true;
  error.value = null;
  try {
    const result = await api.proposeSupplierPrice(request);
    if (id !== lifetime) return;
    if ((result?.status !== "pending" && result?.status !== "approved") || !result.proposal_id || result.order_id !== request.order_id || result.product_id !== request.product_id
      || result.currency !== request.expected_currency || result.open_units !== request.expected_open_units
      || result.price_revision !== request.expected_price_revision || !isUnitRate(result.proposed_unit_rate) || !isUnitRate(result.current_unit_rate)
      || Number(result.proposed_unit_rate) !== Number(request.proposed_unit_rate) || Number(result.current_unit_rate) !== Number(request.expected_unit_rate)) {
      throw new Error("Unconfirmed price proposal");
    }
    clearAttempt(request);
    saved.value = result.proposal_id;
    alreadyApproved.value = result.status === "approved";
  } catch (failure) {
    if (id !== lifetime) return;
    if (failure instanceof ApiError && failure.status === 409 &&
        ["stale_price_proposal", "idempotency_conflict", "supplier_price_proposal_exists"].includes(failure.code)) {
      clearAttempt(request);
      snapshot.value = null;
      error.value = "changed";
    } else {
      // A gateway can lose the reply after the proposal is saved; hold it for exact replay.
      if (!retry && failure instanceof ApiError && !failure.uncertain && failure.status < 500) clearAttempt(request);
      error.value = "write";
    }
  } finally { if (id === lifetime) saving.value = false; }
}

function submit() {
  const current = snapshot.value;
  const exactRate = normalizedRate.value;
  if (!current || !maySubmit.value || exactRate === null) return;
  const request: SupplierPriceProposalRequest = { company_id: props.companyId, order_id: props.orderId, product_id: props.productId,
    operation_reference: crypto.randomUUID(), expected_currency: current.currency, expected_open_units: current.open_units,
    expected_price_revision: current.price_revision, expected_unit_rate: current.unit_rate, proposed_unit_rate: exactRate,
    reason: reason.value.trim() };
  try { sessionStorage.setItem(key, JSON.stringify(request)); }
  catch { error.value = "storage"; return; }
  pending.value = request;
  return send(request, false);
}
</script>

<template>
  <section class="basis-full space-y-2 rounded border border-slate-500 p-3" data-test="supplier-proposal-panel">
    <p class="font-semibold">{{ t("supplierProposalTitle") }} <bdi>{{ sku }}</bdi></p>
    <p>{{ t("supplierProposalOnly") }}</p>
    <p v-if="loading" role="status">{{ t("loading") }}</p>
    <p v-if="error" role="alert" data-test="supplier-proposal-error">{{ t({read: "supplierProposalReadError", write: "supplierProposalWriteError", changed: "supplierProposalChanged", storage: "supplierDraftStorageError"}[error]) }}</p>
    <p v-if="saved" role="status" data-test="supplier-proposal-saved">{{ t(alreadyApproved ? "supplierProposalApproved" : "supplierProposalSaved") }} <bdi>{{ saved }}</bdi></p>
    <template v-if="pending">
      <p data-test="supplier-proposal-pending">{{ t("supplierProposalUnconfirmed") }}
        <bdi dir="ltr">{{ pending.expected_open_units }} × {{ pending.proposed_unit_rate }} {{ pending.expected_currency }}</bdi>
      </p>
      <button type="button" :class="button" :disabled="saving" data-test="supplier-proposal-retry" @click="send(pending, true)">{{ t("pendingRetry") }}</button>
    </template>
    <template v-else-if="snapshot && !saved">
      <p data-test="supplier-proposal-snapshot">{{ t("supplierProposalCurrent") }} <bdi dir="ltr">{{ snapshot.open_units }} × {{ snapshot.unit_rate }} {{ snapshot.currency }}</bdi></p>
      <label class="block">{{ t("supplierProposalNewPrice", { currency: snapshot.currency }) }}
        <input v-model="proposedRate" autocomplete="off" inputmode="decimal" dir="ltr" maxlength="14" :class="input"
          :aria-invalid="proposedRate !== '' && normalizedRate === null" data-test="supplier-proposal-rate" @keydown.enter.prevent />
        <span v-if="proposedRate !== '' && normalizedRate === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("supplierAgreementInvalidRate") }}</span>
      </label>
      <label class="block">{{ t("supplierProposalReason") }}
        <textarea v-model="reason" :class="input" maxlength="280" rows="2" data-test="supplier-proposal-reason" />
      </label>
      <button type="button" :class="button" :disabled="!maySubmit" data-test="supplier-proposal-submit" @click="submit">{{ t("supplierProposalSubmit") }}</button>
    </template>
    <button v-else-if="!loading && !saved" type="button" :class="button" data-test="supplier-proposal-load" @click="load">{{ t("supplierProposalRefresh") }}</button>
    <button type="button" :class="button" :disabled="saving" data-test="supplier-proposal-close" @click="emit('close')">{{ t("supplierProposalClose") }}</button>
  </section>
</template>
