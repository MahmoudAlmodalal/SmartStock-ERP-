<script setup lang="ts">
import { ref, computed, watch } from "vue";
import { api, type ReceiptCost, type ReceiptTerms } from "./api";
import { formatMoney, t } from "./i18n";
import { normalizeDecimalInput } from "./decimal-input";
const props = defineProps<{ company: string; warehouse: string; product: string; quantity: number; review: boolean }>();
const selection = defineModel<ReceiptCost | null>({required:true});
const mode = ref("approved"), currency = ref(""), cost = ref(""), row = ref(""), confirmed = ref(false);
const terms = ref<ReceiptTerms>(), failure = ref(false);
const po = computed(() => terms.value?.orders.find(o => o.row_id === row.value));
const normalizedCost = computed(() => normalizeDecimalInput(cost.value));
const price = computed(() => mode.value === "po" ? po.value?.unit_cost : cost.value === "" ? undefined : normalizedCost.value === null ? NaN : Number(normalizedCost.value));
const rate = computed(() => Number(po.value?.conversion_rate ?? terms.value?.exchange_rate));
const converted = computed(() => Number(price.value) * rate.value);
watch(mode, () => { row.value = cost.value = currency.value = ""; });
watch([mode, currency, cost, row, () => props.quantity], () => { confirmed.value = false; });
watch([mode, currency], async (_, __, cancel) => {
  terms.value = undefined;
  failure.value = false;
  if (mode.value === "approved" || (currency.value && currency.value.length !== 3)) return;
  let current = true;
  cancel(() => { current = false; });
  try {
    const data = await api.receiptTerms(props.company, props.warehouse, props.product, currency.value.toUpperCase());
    if (current) terms.value = data;
  } catch { if (current) failure.value = true; }
}, { immediate:true });
watch([mode, terms, price, po, confirmed, () => props.quantity, cost], () => {
  if (mode.value === "approved") { selection.value = {}; return; }
  selection.value = null;
  if (!terms.value || price.value == null || !Number.isFinite(price.value) || price.value < 0 ||
    (!price.value && (!terms.value.can_confirm || !confirmed.value))) return;
  const zero = price.value === 0 ? { confirm_zero_cost: true as const } : {};
  if (mode.value === "po") {
    if (po.value && props.quantity <= po.value.remaining)
      selection.value = { purchase_order: po.value.name, purchase_order_item: po.value.row_id, ...zero };
  } else if (normalizedCost.value !== null && /^\d{1,12}(\.\d{1,9})?$/.test(normalizedCost.value))
    selection.value = { unit_cost: normalizedCost.value, purchase_currency: currency.value.toUpperCase() || terms.value.base, ...zero };
}, { immediate:true });
</script>
<template>
  <fieldset class="space-y-2 rounded border p-3" :disabled="review">
    <legend>{{ t("pcSource") }}</legend>
    <select v-model="mode" class="field" data-test="price-mode" :aria-label="t('pcSource')">
      <option value="approved">{{ t("pcApproved") }}</option>
      <option value="cost">{{ t("pcUnit") }}</option>
      <option value="po">{{ t("pcPO") }}</option>
    </select>
    <div v-if="mode === 'cost'" class="flex flex-wrap gap-2">
      <label>{{ t("pcUnit") }}<input v-model.trim="cost" class="field" inputmode="decimal" dir="ltr" data-test="unit-cost" :aria-invalid="!!cost && normalizedCost === null"></label>
      <label>{{ t("pcCurrency") }}<input v-model.trim="currency" maxlength="3" class="field uppercase" :placeholder="terms?.base" dir="ltr"></label>
    </div>
    <select v-if="mode === 'po'" v-model="row" class="field" :aria-label="t('pcPO')">
      <option value="">— {{ terms && !terms.orders.length ? t("ordersFilterEmpty") : t("pcPO") }}</option>
      <option v-for="o in terms?.orders" :key="o.row_id" :value="o.row_id">{{ o.name }} · {{ o.supplier }} · {{ o.remaining }} × {{ formatMoney(o.unit_cost) }} {{ o.currency }}</option>
    </select>
    <p v-if="failure" role="alert">{{ t(currency ? "errors.exchange_rate_missing" : "loadFailed") }}</p>
    <p v-if="po && quantity > po.remaining" role="alert">{{ t("errors.receipt_exceeds_order") }}</p>
    <template v-if="terms && price != null && Number.isFinite(price)">
      <p>{{ t("pcExchange") }} <bdi>{{ rate }}</bdi> · {{ t("pcUnit") }} <bdi>{{ formatMoney(converted) }} {{ terms.base }}</bdi>
        · {{ t("total") }} <bdi>{{ formatMoney(quantity * converted) }} {{ terms.base }}</bdi></p>
      <label v-if="price === 0 && terms.can_confirm" class="font-semibold text-amber-800 dark:text-amber-300">
        <input v-model="confirmed" type="checkbox"> {{ t("pcZero") }}
      </label>
      <p v-else-if="price === 0" role="alert">{{ t("errors.zero_cost_forbidden") }}</p>
    </template>
  </fieldset>
</template>
<style scoped>
.field { display:block; width:100%; min-height:2.75rem; padding:.5rem; border:1px solid #94a3b8; border-radius:.4rem; background:var(--surface,Canvas); color:CanvasText }
</style>
