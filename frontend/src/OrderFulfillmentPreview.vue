<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { api, ApiError, type FulfillmentRehearsal } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; orderId: string; enabled: boolean; revision: number; activeOrderId?: string }>();
const emit = defineEmits<{ "session-changed": [error: ApiError]; opened: [orderId: string] }>();
const open = ref(false);
const loading = ref(false);
const snapshot = ref<FulfillmentRehearsal>();
const failure = ref<"failed" | "unavailable">();
let request: AbortController | undefined;
let readDeadline: number | undefined;
const READ_DEADLINE_MS = 12_000;

function cancelDeadline() {
  window.clearTimeout(readDeadline);
  readDeadline = undefined;
}


function clear() {
  const previous = request;
  request = undefined;
  cancelDeadline();
  previous?.abort();
  loading.value = false;
  snapshot.value = undefined;
  failure.value = undefined;
  open.value = false;
}

watch(() => [props.companyId, props.orderId, props.enabled, props.revision], clear, { flush: "sync" });
watch(() => props.activeOrderId, (id) => { if (id !== props.orderId) clear(); }, { flush: "sync" });
onBeforeUnmount(clear);

async function read() {
  if (!props.enabled || !props.companyId || !props.orderId) return;
  clear();
  const company = props.companyId;
  const order = props.orderId;
  const controller = new AbortController();
  request = controller;
  open.value = loading.value = true;
  emit("opened", order);
  readDeadline = window.setTimeout(() => {
    if (request !== controller) return;
    // Invalidate before aborting so a delayed success or rejection cannot replace the retry state.
    readDeadline = undefined;
    request = undefined;
    controller.abort();
    loading.value = false;
    failure.value = "failed";
  }, READ_DEADLINE_MS);
  try {
    const result = await api.orderFulfillmentRehearsal(company, order, controller.signal);
    if (request !== controller) return;
    snapshot.value = result;
  } catch (error) {
    if (request !== controller) return;
    if (error instanceof ApiError && [401, 403, 404, 409].includes(error.status)) {
      failure.value = "unavailable";
      if (error.status === 401 || error.status === 403) emit("session-changed", error);
    } else {
      failure.value = "failed";
    }
  } finally {
    if (request === controller) {
      request = undefined;
      cancelDeadline();
      loading.value = false;
    }
  }
}

const fields = ["ordered", "shelf_reserved", "staged", "shipped", "unclassified"] as const;
</script>

<template>
  <div v-if="enabled" class="mt-2">
    <button type="button" class="action border border-slate-500" :aria-expanded="open"
      data-test="fulfillment-preview-toggle" @click="open ? clear() : read()">
      {{ t(open ? "fulfillmentPreview.close" : "fulfillmentPreview.open") }}
    </button>
    <section v-if="open" :aria-label="t('fulfillmentPreview.open')" :aria-busy="loading"
      class="mt-2 space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600" data-test="fulfillment-preview">
      <p v-if="loading" role="status">{{ t("fulfillmentPreview.loading") }}</p>
      <p v-else-if="failure" role="alert">{{ t("fulfillmentPreview." + failure) }}</p>
      <template v-else-if="snapshot">
        <p>{{ t("fulfillmentPreview.scope") }}</p>
        <div class="overflow-x-auto">
          <table class="w-full text-start">
            <caption class="sr-only">{{ t("fulfillmentPreview.open") }}</caption>
            <thead><tr>
              <th scope="col" class="p-2 text-start">{{ t("fulfillmentPreview.line") }}</th>
              <th v-for="field in fields" :key="field" scope="col" class="p-2 text-start">{{ t("fulfillmentPreview." + field) }}</th>
            </tr></thead>
            <tbody><tr v-for="line in snapshot.lines" :key="line.line_number" data-test="fulfillment-preview-line">
              <th scope="row" class="p-2 text-start"><bdi>{{ numberFormat.format(line.line_number) }}</bdi> · <bdi dir="ltr">{{ line.sku }}</bdi></th>
              <td v-for="field in fields" :key="field" class="p-2" :data-bucket="field">{{ numberFormat.format(line[field]) }}</td>
            </tr></tbody>
          </table>
        </div>
      </template>
      <button v-if="!loading && (snapshot || failure === 'failed')" type="button" class="action border border-slate-500"
        data-test="fulfillment-preview-refresh" @click="read()">{{ t("fulfillmentPreview.refresh") }}</button>
    </section>
  </div>
</template>
