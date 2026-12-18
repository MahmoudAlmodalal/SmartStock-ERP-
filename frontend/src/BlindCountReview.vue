<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type BlindCountReviewLookup, type BlindCountScope } from "./api";
import BlindCountScopeCard from "./BlindCountScopeCard.vue";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; scope: BlindCountScope; buttonClass: string }>();
const emit = defineEmits<{ "session-changed": [] }>();
const reviewed = ref<BlindCountReviewLookup | null>(null);
const busy = ref(false);
const error = ref("");
const evidence = computed(() => reviewed.value && "expected_quantity" in reviewed.value ? reviewed.value : null);
const fmt = (value: number) => numberFormat.value.format(value);
let revision = 0;
let active = true;

function reset() {
  ++revision;
  reviewed.value = null;
  error.value = "";
  busy.value = false;
}

watch(() => [props.companyId, props.scope], reset, { flush: "sync" });

async function openReview() {
  if (!active || busy.value || document.hidden) return;
  reset();
  const request = ++revision;
  const chosen = props.scope;
  busy.value = true;
  try {
    const result = await api.findBlindCountReview({
      company_id: props.companyId, location_id: chosen.location_id, product_id: chosen.product_id,
    });
    if (!active || request !== revision) return;
    const paired = result.state === "independent_review" || result.state === "investigation_required";
    if (paired !== ("expected_quantity" in result)) {
      throw new ApiError("unknown", 0, "The review evidence was not valid for the current count state.");
    }
    if ("expected_quantity" in result) {
      const same = result.scope?.location_id === chosen.location_id && result.scope?.product_id === chosen.product_id
        && result.scope?.warehouse_id === chosen.warehouse_id && result.scope?.unit_code === "pcs";
      const all = [result.expected_quantity, result.first_quantity, result.recount_quantity];
      if (result.final_quantity !== undefined) all.push(result.final_quantity);
      const validRehearsal = result.zero_adjustment_rehearsed === undefined
        || (result.zero_adjustment_rehearsed === true && result.state === "independent_review"
          && result.final_quantity === undefined && result.expected_quantity === result.first_quantity
          && result.expected_quantity === result.recount_quantity);
      const reservations = result.reservation_context;
      const observed = result.final_quantity ?? (result.first_quantity === result.recount_quantity ? result.first_quantity : undefined);
      const validReservations = reservations === undefined || (!!reservations
        && Number.isInteger(reservations.reserved_quantity) && reservations.reserved_quantity >= 0
        && reservations.reserved_quantity <= 1_000_000
        && reservations.shortfall_quantity === (observed === undefined ? undefined : Math.max(0, reservations.reserved_quantity - observed)));
      if (!same || !validRehearsal || !validReservations || all.some(n => !Number.isInteger(n) || n < 0 || n > 1_000_000)) {
        throw new ApiError("unknown", 0, "The count review response did not match the requested scope.");
      }
    }
    reviewed.value = result;
  } catch (e) {
    if (!active || request !== revision) return;
    error.value = e instanceof ApiError ? e.code : "unknown";
    if (error.value === "authentication_required") emit("session-changed");
  } finally {
    if (active && request === revision) busy.value = false;
  }
}

function hideWhenAway() {
  if (document.hidden) reset();
}

onMounted(() => {
  document.addEventListener("visibilitychange", hideWhenAway);
  window.addEventListener("pagehide", reset);
});
onBeforeUnmount(() => {
  active = false;
  ++revision;
  document.removeEventListener("visibilitychange", hideWhenAway);
  window.removeEventListener("pagehide", reset);
});
</script>

<template>
  <section class="space-y-3 border-t border-slate-300 pt-3 dark:border-slate-700" data-test="blind-review-panel">
    <button type="button" :class="buttonClass" :disabled="busy" data-test="blind-review-open" @click="openReview">
      {{ t(reviewed ? "blindReviewRefresh" : "blindReviewOpen") }}
    </button>
    <p v-if="busy" role="status">{{ t("loading") }}</p>
    <p v-if="error" role="alert" data-test="blind-review-error">{{ t("errors." + error) }}</p>
    <div v-if="reviewed" class="space-y-3" data-test="blind-review-result">
      <p role="status" data-test="blind-review-state">{{ t("blindReviewState." + reviewed.state) }}</p>
      <template v-if="evidence">
        <BlindCountScopeCard :scope="evidence.scope" />
        <dl class="grid grid-cols-1 gap-2 rounded border border-slate-300 p-3 text-sm sm:grid-cols-2 dark:border-slate-700" data-test="blind-review-evidence">
          <div><dt class="font-semibold">{{ t("blindReviewExpected") }}</dt><dd><bdi class="num">{{ fmt(evidence.expected_quantity) }}</bdi></dd></div>
          <div><dt class="font-semibold">{{ t("blindReviewFirst") }}</dt><dd><bdi class="num">{{ fmt(evidence.first_quantity) }}</bdi></dd></div>
          <div><dt class="font-semibold">{{ t("blindReviewRecount") }}</dt><dd><bdi class="num">{{ fmt(evidence.recount_quantity) }}</bdi></dd></div>
          <div v-if="evidence.final_quantity !== undefined"><dt class="font-semibold">{{ t("blindReviewFinal") }}</dt><dd><bdi class="num">{{ fmt(evidence.final_quantity) }}</bdi></dd></div>
        </dl>
        <dl v-if="evidence.reservation_context" class="space-y-1 text-sm" data-test="blind-review-reservations">
          <div><dt class="font-semibold">{{ t("blindReviewReserved") }}</dt><dd><bdi class="num">{{ fmt(evidence.reservation_context.reserved_quantity) }}</bdi></dd></div>
          <div v-if="evidence.reservation_context.shortfall_quantity !== undefined"><dt class="font-semibold">{{ t("blindReviewReservationShortfall") }}</dt><dd><bdi class="num">{{ fmt(evidence.reservation_context.shortfall_quantity) }}</bdi></dd></div>
        </dl>
        <p v-if="evidence.reservation_context && evidence.reservation_context.shortfall_quantity === undefined" class="text-sm">
          {{ t("blindReviewReservationPending") }}
        </p>
        <p v-if="evidence.zero_adjustment_rehearsed === true" class="text-sm" data-test="blind-review-rehearsal">
          {{ t("blindReviewZeroRehearsed") }}
        </p>
      </template>
      <p class="text-sm">{{ t("blindReviewReadOnly") }}</p>
      <button type="button" :class="buttonClass" data-test="blind-review-hide" @click="reset">{{ t("blindReviewHide") }}</button>
    </div>
  </section>
</template>
