<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { api, ApiError, type AssignedPickPreview } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; login: string }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const order = ref("");
const result = ref<AssignedPickPreview | null>(null);
const error = ref<"invalid" | "unavailable" | "failed" | "">("");
const busy = ref(false);
let request = 0;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function reset() {
  ++request;
  result.value = null;
  error.value = "";
  busy.value = false;
}
watch([() => props.companyId, () => props.login], () => {
  order.value = "";
  reset();
}, { flush: "sync" });
watch(order, reset, { flush: "sync" });
onBeforeUnmount(reset);

async function lookup() {
  if (busy.value) return;
  reset();
  const id = order.value.trim().toLowerCase();
  if (!uuid.test(id)) {
    error.value = "invalid";
    return;
  }
  const current = request;
  busy.value = true;
  try {
    const next = await api.assignedPickPreview(props.companyId, id);
    if (current !== request) return;
    if (next.order_id !== id) {
      error.value = "failed";
      return;
    }
    result.value = next;
  } catch (e) {
    if (current !== request) return;
    error.value = e instanceof ApiError && [403, 404].includes(e.status) ? "unavailable" : "failed";
    if (e instanceof ApiError && e.code === "authentication_required") emit("session-changed", e);
  } finally {
    if (current === request) busy.value = false;
  }
}
</script>

<template>
  <section class="space-y-3 rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800"
           data-test="assigned-pick-preview">
    <h2 class="text-lg font-semibold">{{ t("assignedPickTitle") }}</h2>
    <p class="text-sm">{{ t("assignedPickReadOnly") }}</p>
    <form class="flex flex-wrap items-end gap-2" @submit.prevent="lookup">
      <label class="min-w-0 grow">
        <span class="block text-sm font-medium">{{ t("assignedPickOrder") }}</span>
        <input v-model="order" dir="ltr" spellcheck="false" autocapitalize="off" autocomplete="off"
               class="field w-full" :aria-invalid="error === 'invalid'" data-test="assigned-pick-reference" />
      </label>
      <button class="action" :disabled="busy" :aria-busy="busy" data-test="assigned-pick-open">{{ t("assignedPickOpen") }}</button>
    </form>
    <p v-if="error" role="alert" class="text-sm font-medium" data-test="assigned-pick-error">
      {{ t(error === "invalid" ? "assignedPickInvalid" : error === "unavailable" ? "assignedPickUnavailable" : "assignedPickFailed") }}
    </p>
    <ul v-if="result" class="divide-y" aria-live="polite">
      <li v-for="(line, index) in result.lines" :key="index" class="flex flex-wrap gap-3 py-2" data-test="assigned-pick-line">
        <bdi>{{ line.sku }}</bdi>
        <span>{{ t("colShelf") }}: <bdi>{{ line.shelf }}</bdi></span>
        <span>{{ t("colQty") }}: {{ numberFormat.format(line.quantity) }}</span>
      </li>
    </ul>
  </section>
</template>
