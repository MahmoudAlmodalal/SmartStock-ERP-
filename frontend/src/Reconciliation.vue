<script setup lang="ts">
import type {BatchSummary} from "./api";
import {t} from "./i18n";
defineProps<{ summary:BatchSummary }>();
</script>
<template>
  <div class="space-y-1 text-sm" data-test="reconciliation">
    <p>{{ t("exportInvoices") }} {{ summary.invoice_count }} · {{ t("exportCredits") }} {{ summary.credit_count }}</p>
    <p v-for="row in summary.totals" :key="row.currency">
      <strong>{{ row.currency }}</strong> · {{ t("exportNet") }} {{ row.net }} · {{ t("billingTax") }} {{ row.tax }} · {{ t("quickTotal") }} {{ row.total }}
    </p>
    <p class="font-semibold">{{ t("quickTotal") }} · <bdi>{{ summary.base_total }} {{ summary.base_currency }}</bdi></p>
    <details v-if="summary.skipped.length"><summary>{{ t("exportSkipped") }} ({{ summary.skipped.length }})</summary>{{ summary.skipped.join(" · ") }}</details>
  </div>
</template>
