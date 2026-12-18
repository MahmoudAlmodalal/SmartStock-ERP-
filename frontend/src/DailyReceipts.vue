<script setup lang="ts">
import { ref, watch } from "vue";
import { api, ApiError, type DailyReceipt } from "./api";
import { t, locale } from "./i18n";
import LocalDate from "./LocalDate.vue";
import { normalizeDecimalInput } from "./decimal-input";

const props = defineProps<{ companyId: string }>();
const day = ref("");
const busy = ref(false);
const error = ref("");
const rows = ref<DailyReceipt[]>();
const observed = ref<Record<string, string>>({});
let generation = 0;

function clear() {
  ++generation;
  busy.value = false;
  error.value = "";
  rows.value = undefined;
  observed.value = {};
}
watch([day, () => props.companyId], clear, { flush: "sync" });

async function check() {
  if (!day.value || busy.value) return;
  clear();
  const current = generation;
  busy.value = true;
  try {
    const result = await api.dailyReceipts(props.companyId, day.value);
    if (generation !== current) return;
    if (result.day !== day.value) throw new Error("Unexpected posting day");
    rows.value = result.totals;
  } catch (e) {
    if (generation === current) error.value = e instanceof ApiError ? "errors." + e.code : "loadFailed";
  } finally {
    if (generation === current) busy.value = false;
  }
}
const key = (row: DailyReceipt) => row.method + row.currency;
// Match the server's two-decimal receipt contract without binary floats.
function cents(value: string) {
  const [units, fraction = ""] = value.split(/[.,]/);
  return BigInt(units) * 100n + BigInt(fraction.padEnd(2, "0"));
}
function display(amount: bigint) {
  const absolute = amount < 0n ? -amount : amount;
  const separator = locale.value === "de" ? "," : ".";
  return (amount < 0n ? "−" : "") + (absolute / 100n).toString() + separator
    + (absolute % 100n).toString().padStart(2, "0");
}
function difference(row: DailyReceipt) {
  const raw = observed.value[key(row)];
  const value = raw ? normalizeDecimalInput(raw) : null;
  if (!value || !/^\d{1,18}(\.\d{1,2})?$/.test(value)) return null;
  return display(cents(value) - cents(row.amount));
}
</script>

<template>
  <section class="panel space-y-3" data-test="daily-receipts" aria-labelledby="daily-title">
    <h3 id="daily-title" class="text-lg font-semibold">{{ t("dailyReceipts") }}</h3>
    <p class="text-sm">{{ t("receiptBasis") }}</p>
    <form class="flex flex-wrap items-end gap-2" @submit.prevent="check">
      <label class="min-w-0">{{ t("receiptDay") }}
        <LocalDate type="date" v-model="day" required class="field" data-test="receipt-day" />
      </label>
      <button type="submit" class="action" :disabled="busy || !day">{{ t("receiptCheck") }}</button>
    </form>
    <p v-if="busy" role="status">{{ t("loading") }}</p>
    <p v-else-if="error" role="alert">{{ t(error) }}</p>
    <p v-else-if="rows && !rows.length" role="status">{{ t("receiptEmpty") }}</p>
    <ul v-else-if="rows" class="grid gap-3 md:grid-cols-2">
      <li v-for="row in rows" :key="key(row)" class="min-w-0 space-y-2 border-t pt-3">
        <strong>{{ t(row.method === "cash" ? "payCash" : "payCardTerminal") }} ·
          <bdi dir="ltr">{{ display(cents(row.amount)) }} {{ row.currency }}</bdi>
        </strong>
        <p>{{ t("receiptCount", { count: row.count }) }}</p>
        <p v-if="row.exceptions" role="alert">{{ t("receiptException", { count: row.exceptions }) }}</p>
        <label v-else class="block">{{ t("receiptComparison") }} · {{ row.currency }}
          <input v-model.trim="observed[key(row)]" class="field" inputmode="decimal" dir="ltr"
            autocomplete="off" maxlength="21" :aria-invalid="!!observed[key(row)] && difference(row) === null" />
          <span v-if="observed[key(row)] && difference(row) === null" role="alert">{{ t("invalidReceiptTotal") }}</span>
          <output v-else-if="difference(row) !== null" class="block pt-2">
            {{ t("receiptVariance") }} <bdi dir="ltr">{{ difference(row) }} {{ row.currency }}</bdi>
          </output>
        </label>
      </li>
    </ul>
  </section>
</template>
