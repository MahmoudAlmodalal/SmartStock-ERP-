<script setup lang="ts">
import { computed, ref, watch } from "vue";
import PutawayPreview from "./PutawayPreview.vue";
import { usePutawayPreview, usePutawaySourceChoices, type PutawaySelection, type PutawayScope,
  type PutawaySnapshot, type PutawaySourceScope, type PutawaySourceBundle } from "./putaway-preview-state";
import { t } from "./i18n";
import { parsePutawayQuantity } from "./putaway-quantity";

const props = defineProps<{
  selection: PutawaySelection | null;
  read: (scope: PutawayScope, signal: AbortSignal) => Promise<PutawaySnapshot>;
  sourceScope?: PutawaySourceScope | null;
  readSources?: (scope: PutawaySourceScope, signal: AbortSignal) => Promise<PutawaySourceBundle>;
}>();
const usesSourceChoices = computed(() => typeof props.readSources === "function");
const candidates = usePutawaySourceChoices(computed(() => usesSourceChoices.value ? props.sourceScope ?? null : null),
  (scope, signal) => props.readSources!(scope, signal));
const { sourceChoices, selectedKey, sourceLoading, sourceUnavailable, sourceIdentityReview, chosenSelection, refreshSources, selectSource } = candidates;
const selected = computed(() => usesSourceChoices.value ? chosenSelection.value : props.selection);
const quantityText = ref("");
const quantity = computed(() => parsePutawayQuantity(quantityText.value));
const { scope, snapshot, loading, unavailable, identityReview, refresh } = usePutawayPreview(selected, (s, signal) => props.read(s, signal));
watch(scope, () => { quantityText.value = ""; }, { flush: "sync" });
</script>

<template>
  <section v-if="usesSourceChoices && sourceScope" class="space-y-2" data-test="putaway-source-picker"
    :aria-label="t('putawayPreview.sourcePicker')">
    <button type="button" class="rounded border px-3 py-2" data-test="putaway-source-refresh"
      :disabled="sourceLoading" @click="refreshSources">{{ t("putawayPreview.refreshSources") }}</button>
    <p v-if="sourceLoading" role="status">{{ t("putawayPreview.loading") }}</p>
    <p v-else-if="sourceIdentityReview" role="status" data-test="putaway-source-identity-review">{{ t("putawayPreview.identityReview") }}</p>
    <p v-else-if="sourceUnavailable" role="status" data-test="putaway-source-unavailable">{{ t("putawayPreview.scopeUnavailable") }}</p>
    <p v-else-if="sourceChoices?.length === 0" role="status" data-test="putaway-source-empty">{{ t("putawayPreview.noSources") }}</p>
    <label v-else-if="sourceChoices?.length" class="block">
      {{ t("putawayPreview.sourcePicker") }}
      <select class="block w-full rounded border p-2" data-test="putaway-source-line" :value="selectedKey"
        @change="selectSource(($event.target as HTMLSelectElement).value)">
        <option value="">{{ t("putawayPreview.chooseSource") }}</option>
        <option v-for="row in sourceChoices" :key="row.receiptLineKey" :value="row.receiptLineKey">
          {{ row.sku }} · {{ row.receiptLineKey }}
        </option>
      </select>
    </label>
  </section>
  <section v-if="selected" class="space-y-3" data-test="putaway-panel" :aria-label="t('putawayPreview.title')" :aria-busy="loading">
    <button type="button" class="rounded border px-3 py-2" data-test="putaway-refresh" :disabled="loading" @click="refresh">
      {{ t('putawayPreview.refresh') }}
    </button>
    <p v-if="loading" role="status" data-test="putaway-loading">{{ t('putawayPreview.loading') }}</p>
    <p v-else-if="identityReview" role="status" data-test="putaway-identity-review">{{ t("putawayPreview.identityReview") }}</p>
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
