<script setup lang="ts">
import type { PaymentBalance } from "./api";
import { localizeAmount, t } from "./i18n";

defineProps<{ balance: PaymentBalance }>();
const badges = {
  unpaid: ["payUnpaid", "bg-red-100 text-red-900"],
  partial: ["payPartial", "bg-amber-100 text-amber-900"],
  paid: ["payPaid", "bg-green-100 text-green-900"],
};
</script>

<template>
  <div v-if="balance.payment_status" class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm tabular-nums" data-test="payment-summary">
    <span :class="['rounded-full px-3 py-1 font-semibold', badges[balance.payment_status][1]]" data-test="payment-badge">
      {{ t(badges[balance.payment_status][0]) }}
    </span>
    <span>{{ t("payTotal") }} <bdi dir="ltr">{{ localizeAmount(balance.total_amount) }} {{ balance.currency }}</bdi></span>
    <span>{{ t("payReceived") }} <bdi dir="ltr">{{ localizeAmount(balance.paid_amount) }} {{ balance.currency }}</bdi></span>
    <strong>{{ t("payDue") }} <bdi dir="ltr">{{ localizeAmount(balance.outstanding_amount) }} {{ balance.currency }}</bdi></strong>
  </div>
  <span v-else class="text-sm">{{ t("payUnavailable") }}</span>
</template>
