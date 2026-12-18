<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError } from "./api";
import { numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; orderId: string; login: string; blocked: boolean }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const code = ref("");
const minutes = ref(0);
const busy = ref(false);
const status = ref<"failed" | "expired" | "">("");
const printed = /^(?:[A-Z2-7]{4}-){3}[A-Z2-7]$/;
let revision = 0;
let timer: number | undefined;
let expiresAt = 0;

function reset() {
  revision++;
  window.clearTimeout(timer);
  expiresAt = 0;
  code.value = "";
  status.value = "";
  busy.value = false;
}

watch([() => props.companyId, () => props.orderId, () => props.login], reset, { flush: "sync" });
function updateExpiry() {
  window.clearTimeout(timer);
  if (!code.value) return;
  const remaining = expiresAt - Date.now();
  if (remaining <= 0) {
    code.value = "";
    status.value = "expired";
    return;
  }
  minutes.value = Math.ceil(remaining / 60000);
  timer = window.setTimeout(updateExpiry, remaining - (minutes.value - 1) * 60000);
}

onMounted(() => {
  document.addEventListener("visibilitychange", updateExpiry);
  window.addEventListener("pageshow", updateExpiry);
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", updateExpiry);
  window.removeEventListener("pageshow", updateExpiry);
  reset();
});

async function issue() {
  if (busy.value || code.value || props.blocked) return;
  const request = ++revision;
  const started = Date.now();
  status.value = "";
  busy.value = true;
  try {
    const data = await api.issueAssignedPickReference(props.companyId, props.orderId);
    if (request !== revision) return;
    if (!printed.test(data.reference) || data.expires_in !== 15 * 60) {
      status.value = "failed";
      return;
    }
    expiresAt = started + data.expires_in * 1000;
    code.value = data.reference;
    updateExpiry();
  } catch (error) {
    if (request !== revision) return;
    status.value = "failed";
    if (error instanceof ApiError && error.code === "authentication_required") emit("session-changed", error);
  } finally {
    if (request === revision) busy.value = false;
  }
}
</script>

<template>
  <section class="my-2 space-y-2 rounded border border-slate-300 p-3 dark:border-slate-700"
           data-test="assigned-pick-handoff">
    <h3 class="text-sm font-semibold">{{ t("assignedPickHandoffTitle") }}</h3>
    <p class="text-sm">{{ t("assignedPickHandoffScope") }}</p>
    <button type="button" class="action" :disabled="blocked || busy || !!code" :aria-busy="busy"
            data-test="assigned-pick-issue" @click="issue">{{ t("assignedPickIssue") }}</button>
    <p v-if="code" role="status" class="flex flex-wrap items-center gap-2">
      <bdi dir="ltr" class="select-all font-mono font-semibold" data-test="assigned-pick-issued-code">{{ code }}</bdi>
      <span class="text-sm">{{ t("assignedPickHandoffExpires", { minutes: numberFormat.format(minutes) }) }}</span>
    </p>
    <p v-else-if="status" role="status" class="text-sm" data-test="assigned-pick-handoff-feedback">
      {{ t(status === "expired" ? "assignedPickHandoffExpired" : "assignedPickHandoffFailed") }}
    </p>
  </section>
</template>
