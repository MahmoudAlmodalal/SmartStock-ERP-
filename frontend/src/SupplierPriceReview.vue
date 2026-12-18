<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { api, type SupplierPriceReview } from "./api";
import { t } from "./i18n";
import { isUnitRate } from "./supplier-price-proposal";

const props = defineProps<{companyId: string}>();
const reference = ref("");
const reason = ref("");
const snapshot = ref<SupplierPriceReview | null>(null);
const loading = ref(false);
const saving = ref(false);
const error = ref<"read" | "approve" | null>(null);
let epoch = 0;
const proposalId = computed(() => reference.value.trim().toLowerCase());
const validRef = computed(() => /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/.test(proposalId.value));
onBeforeUnmount(() => { ++epoch; });
watch(proposalId, () => {
  ++epoch;
  snapshot.value = null;
  loading.value = false;
  saving.value = false;
  error.value = null;
  reason.value = "";
}, { flush: "sync" });

async function load() {
  if (!validRef.value || saving.value || loading.value) return;
  const id = proposalId.value;
  const here = ++epoch;
  loading.value = true;
  error.value = null;
  snapshot.value = null;
  try {
    const result = await api.reviewSupplierPriceProposal(props.companyId, id);
    if (here !== epoch) return;
    if (result?.proposal_id !== id || !["pending", "approved", "unavailable"].includes(result.state) ||
      !Number.isSafeInteger(result.open_units) || result.open_units <= 0 || !/^[A-Z]{3}$/.test(result.currency) ||
      !Number.isSafeInteger(result.price_revision) || result.price_revision < 0 || result.price_revision >= Number.MAX_SAFE_INTEGER ||
      !isUnitRate(result.current_unit_rate) || !isUnitRate(result.proposed_unit_rate)) throw new Error("Bad review snapshot");
    snapshot.value = result;
    if (result.state !== "pending") reason.value = "";
  } catch { if (here === epoch) error.value = "read"; }
  finally { if (here === epoch) loading.value = false; }
}

const canApprove = computed(() => snapshot.value?.state === "pending" && !!reason.value.trim()
  && reason.value.trim().length <= 280 && !loading.value && !saving.value);
async function approve() {
  const current = snapshot.value;
  if (!canApprove.value || !current) return;
  const here = ++epoch;
  const reviewReason = reason.value.trim();
  saving.value = true;
  error.value = null;
  try {
    const result = await api.approveSupplierPriceProposal({ company_id: props.companyId, proposal_id: current.proposal_id, review_reason: reviewReason });
    if (here !== epoch) return;
    if (result?.status !== "approved" || result.proposal_id !== current.proposal_id || result.price_revision !== current.price_revision + 1) {
      throw new Error("Unconfirmed approval");
    }
    snapshot.value = { ...current, state: "approved" };
    reason.value = "";
  } catch {
    if (here === epoch) { snapshot.value = null; error.value = "approve"; }
  } finally { if (here === epoch) saving.value = false; }
}
</script>

<template>
  <section class="panel space-y-3" data-test="supplier-price-review">
    <h2 class="text-lg font-semibold">{{ t("supplierReviewTitle") }}</h2>
    <label class="block">{{ t("supplierReviewReference") }}
      <input v-model="reference" class="field" dir="ltr" maxlength="36" autocomplete="off" :disabled="saving"
        data-test="supplier-review-reference" @keydown.enter.prevent="load" />
    </label>
    <button type="button" class="action" :disabled="!validRef || loading || saving" data-test="supplier-review-load" @click="load">{{ t("supplierReviewLoad") }}</button>
    <p v-if="loading || saving" role="status">{{ t("loading") }}</p>
    <p v-if="error" role="alert">{{ t(error === "read" ? "supplierReviewReadError" : "supplierReviewApproveError") }}</p>
    <div v-if="snapshot" class="space-y-2" data-test="supplier-review-evidence">
      <p><bdi>{{ snapshot.sku || snapshot.product_id }}</bdi> · <bdi>{{ snapshot.order_id }}</bdi></p>
      <p>{{ t("supplierReviewMaker") }} <bdi>{{ snapshot.proposed_by }}</bdi> · {{ snapshot.reason }}</p>
      <p>{{ t("supplierReviewAmounts", { units: snapshot.open_units }) }} <bdi dir="ltr">{{ snapshot.current_unit_rate }} → {{ snapshot.proposed_unit_rate }} {{ snapshot.currency }}</bdi></p>
      <p v-if="snapshot.state === 'approved'" role="status" data-test="supplier-review-approved">{{ t("supplierReviewApproved") }}</p>
      <p v-else-if="snapshot.state === 'unavailable'" role="status" data-test="supplier-review-unavailable">{{ t("supplierReviewUnavailable") }}</p>
      <template v-else>
        <p>{{ t("supplierReviewScope") }}</p>
        <label class="block">{{ t("supplierReviewReason") }}
          <textarea v-model="reason" maxlength="280" rows="2" class="field" :disabled="saving" data-test="supplier-review-reason" />
        </label>
        <button type="button" class="action" :disabled="!canApprove" data-test="supplier-review-approve" @click="approve">{{ t("supplierReviewApprove") }}</button>
      </template>
    </div>
  </section>
</template>
