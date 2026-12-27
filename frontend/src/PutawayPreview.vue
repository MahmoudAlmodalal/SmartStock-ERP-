<script setup lang="ts">
import { computed } from "vue";
import { numberFormat, t } from "./i18n";

import { samePutawayScope, type PutawayScope, type PutawaySnapshot } from "./putaway-preview-state";

const props = defineProps<{
  scope: PutawayScope;
  snapshot: PutawaySnapshot | null;
  quantity: number | null;
}>();

const quantityValid = (value: number) => Number.isSafeInteger(value) && value >= 0;
const visible = computed(() => {
  const row = props.snapshot;
  const view = props.scope;
  if (!row || typeof row.sku !== "string" || !row.sku.trim() ||
      typeof row.warehouseName !== "string" || !row.warehouseName.trim() || typeof row.shelfCode !== "string" ||
      !row.shelfCode.trim() || !samePutawayScope(view, row) ||
      !quantityValid(row.heldQuantity) || !quantityValid(row.receiptRemaining) || !quantityValid(row.shelfAvailable)) return null;
  return row;
});
const movable = computed(() => visible.value ? Math.min(visible.value.heldQuantity, visible.value.receiptRemaining) : 0);
const projection = computed(() => {
  const row = visible.value;
  const quantity = props.quantity;
  if (!row || quantity === null || !quantityValid(quantity) || quantity < 1 || quantity > movable.value ||
      !quantityValid(row.shelfAvailable + quantity)) return null;
  return { held: row.heldQuantity - quantity, shelf: row.shelfAvailable + quantity };
});
const limitSource = computed(() => {
  const row = visible.value;
  if (!row || props.quantity === null || !quantityValid(props.quantity) ||
      props.quantity <= movable.value || row.receiptRemaining === row.heldQuantity) return "";
  return row.receiptRemaining < row.heldQuantity ? "receiptLimit" : "benchLimit";
});
const fmt = (value: number) => numberFormat.value.format(value);
</script>

<template>
  <section class="rounded border p-3" data-test="putaway-preview" :aria-label="t('putawayPreview.title')">
    <h3 class="font-semibold">{{ t('putawayPreview.title') }}</h3>
    <p>{{ t('putawayPreview.readOnly') }}</p>
    <template v-if="visible">
      <p class="font-medium"><bdi data-test="putaway-sku">{{ visible.sku }}</bdi></p>
      <p class="font-medium" data-test="putaway-destination">
        {{ t('putawayPreview.destination') }}: <bdi data-test="putaway-warehouse">{{ visible.warehouseName }}</bdi> ·
        <bdi data-test="putaway-shelf-code">{{ visible.shelfCode }}</bdi>
      </p>
      <dl class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div><dt>{{ t('putawayPreview.held') }}</dt><dd data-test="putaway-held">{{ fmt(visible.heldQuantity) }}</dd></div>
        <div><dt>{{ t('putawayPreview.shelf') }}</dt><dd data-test="putaway-shelf">{{ fmt(visible.shelfAvailable) }}</dd></div>
        <div><dt>{{ t('putawayPreview.receiptRemaining') }}</dt><dd data-test="putaway-receipt-remaining">{{ fmt(visible.receiptRemaining) }}</dd></div>
        <div><dt>{{ t('putawayPreview.movable') }}</dt><dd data-test="putaway-movable">{{ fmt(movable) }}</dd></div>
      </dl>
      <dl v-if="projection" data-test="putaway-projection" class="mt-2 grid grid-cols-1 gap-2 border-t pt-2 sm:grid-cols-2">
        <div><dt>{{ t('putawayPreview.projectedHeld') }}</dt><dd data-test="putaway-after-held">{{ fmt(projection.held) }}</dd></div>
        <div><dt>{{ t('putawayPreview.projectedShelf') }}</dt><dd data-test="putaway-after-shelf">{{ fmt(projection.shelf) }}</dd></div>
      </dl>
      <p v-else-if="visible.receiptRemaining === 0" data-test="putaway-receipt-complete" role="status">{{ t('putawayPreview.receiptComplete') }}</p>
      <p v-else-if="visible.heldQuantity === 0" data-test="putaway-bench-empty" role="status">{{ t('putawayPreview.benchEmpty') }}</p>
      <p v-else-if="quantity !== null" data-test="putaway-quantity-unavailable" role="status">
        {{ limitSource ? t('putawayPreview.' + limitSource, { quantity: fmt(movable) }) : t('putawayPreview.quantityUnavailable') }}
      </p>
    </template>
    <p v-else data-test="putaway-scope-unavailable" role="status">{{ t('putawayPreview.scopeUnavailable') }}</p>
  </section>
</template>
