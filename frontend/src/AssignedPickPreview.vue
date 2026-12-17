<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type AssignedPickLine } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; login: string }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const order = ref("");
const result = ref<{ lines: AssignedPickLine[] } | null>(null);
const error = ref<"invalid" | "unavailable" | "failed" | "">("");
const busy = ref(false);
let request = 0;
let recheckOnReturn = false;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function shortReference(value: string) {
  if (!/^[A-Z2-7-]{13,16}$/i.test(value)) return null;
  const compact = value.replace(/-/g, "").toUpperCase();
  return compact.length === 13 ? compact : null;
}

function typedReference(value: string) {
  // Arabic keyboards may enter either digit set. The request and server echo
  // still use the same ASCII Base32 code and the same existing access checks.
  return shortReference(value.replace(/[٠-٩۰-۹]/g, digit => {
    const codePoint = digit.charCodeAt(0);
    return String(codePoint - (codePoint < 0x06f0 ? 0x0660 : 0x06f0));
  }));
}

function reset() {
  ++request;
  result.value = null;
  error.value = "";
  busy.value = false;
}
watch([() => props.companyId, () => props.login], () => {
  order.value = "";
  recheckOnReturn = false;
  reset();
}, { flush: "sync" });
watch(order, () => {
  recheckOnReturn = false;
  reset();
}, { flush: "sync" });

function suspendPreview() {
  // A reservation or warehouse assignment may change while the worker is away.
  // Hide the previous shelf information and disregard any in-flight response.
  recheckOnReturn ||= !!result.value || busy.value;
  if (recheckOnReturn) reset();
}

async function resumePreview() {
  if (document.visibilityState === "hidden" || !recheckOnReturn) return;
  const suspendedRequest = request;
  // Allow the parent to flush any company or session change before reusing input.
  await nextTick();
  if (document.hidden || !recheckOnReturn || suspendedRequest !== request) return;
  recheckOnReturn = false;
  void lookup();
}

function onVisibilityChange() {
  if (document.visibilityState === "hidden") suspendPreview();
  else resumePreview();
}

onMounted(() => {
  document.addEventListener("visibilitychange", onVisibilityChange);
  window.addEventListener("pagehide", suspendPreview);
  window.addEventListener("pageshow", resumePreview);
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", onVisibilityChange);
  window.removeEventListener("pagehide", suspendPreview);
  window.removeEventListener("pageshow", resumePreview);
  reset();
});

async function lookup() {
  if (busy.value) return;
  reset();
  const raw = order.value.trim();
  const id = uuid.test(raw) ? raw.toLowerCase() : null;
  const reference = typedReference(raw);
  if (!id && !reference) {
    error.value = "invalid";
    return;
  }
  const current = request;
  busy.value = true;
  try {
    if (id) {
      const next = await api.assignedPickPreview(props.companyId, id);
      if (current !== request) return;
      if (next.order_id !== id) {
        error.value = "failed";
        return;
      }
      result.value = { lines: next.lines };
    } else if (reference) {
      const next = await api.assignedPickByReference(props.companyId, reference);
      if (current !== request) return;
      if (shortReference(next.reference) !== reference) {
        error.value = "failed";
        return;
      }
      result.value = { lines: next.lines };
    }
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
    <div role="status" aria-atomic="true" data-test="assigned-pick-read-status">
      <span v-if="busy" class="block text-sm">{{ t("assignedPickChecking") }}</span>
    </div>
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
