<script setup lang="ts">
import { computed, ref, watch } from "vue";
import PutawayPreview from "./PutawayPreview.vue";
import { usePutawayPreview, type PutawaySelection, type PutawayScope, type PutawaySnapshot } from "./putaway-preview-state";
import { t } from "./i18n";

const props = defineProps<{
  selection: PutawaySelection | null;
  read: (scope: PutawayScope, signal: AbortSignal) => Promise<PutawaySnapshot>;
}>();
const selected = computed(() => props.selection);
const quantityText = ref("");
const quantity = computed(() => {
  if (!quantityText.value) return null;
  return /^[0-9]+$/.test(quantityText.value) ? Number(quantityText.value) : Number.NaN;
});
const { scope, snapshot, loading, unavailable, refresh } = usePutawayPreview(selected, (s, signal) => props.read(s, signal));
watch(scope, () => { quantityText.value = ""; }, { flush: "sync" });
</script>

<template>
  <section v-if="selected" class="space-y-3" data-test="putaway-panel" :aria-label="t('putawayPreview.title')" :aria-busy="loading">
    <button type="button" class="rounded border px-3 py-2" data-test="putaway-refresh" :disabled="loading" @click="refresh">
      {{ t('putawayPreview.refresh') }}
    </button>
    <p v-if="loading" role="status" data-test="putaway-loading">{{ t('putawayPreview.loading') }}</p>
    <p v-else-if="unavailable" role="status" data-test="putaway-unavailable">{{ t('putawayPreview.scopeUnavailable') }}</p>
    <template v-else-if="scope && snapshot">
      <label class="block">
        {{ t('putawayPreview.tryQuantity') }}
        <input v-model="quantityText" data-test="putaway-preview-quantity" type="text" inputmode="numeric"
               maxlength="16" autocomplete="off" class="block w-full rounded border p-2">
      </label>
      <PutawayPreview :scope="scope" :snapshot="snapshot" :quantity="quantity" />
    </template>
  </section>
</template>
