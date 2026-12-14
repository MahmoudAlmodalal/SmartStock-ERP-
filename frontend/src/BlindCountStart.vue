<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { api, ApiError, type BlindCountScope, type BlindCountState } from "./api";
import { blindCountDraftKey, isBlindCountId, loadBlindCountDraft, storeBlindCountDraft, type BlindCountDraft } from "./blind-count-draft";
import { t } from "./i18n";
import { newOperationRef } from "./pending";

const props = defineProps<{ companyId: string; login: string; scope: BlindCountScope | null; buttonClass: string }>();
const emit = defineEmits<{ "session-changed": []; "has-draft": [present: boolean] }>();
const draft = ref<BlindCountDraft | null>(null);
const savedScope = ref<BlindCountScope | null>(null);
const timing = ref<BlindCountState | null>(null);
const error = ref("");
const storageError = ref(false);
const busy = ref(false);
const sessionVerified = ref(true);
let current = true;
let statusRevision = 0;
let interval: ReturnType<typeof setInterval>;
const recoveryScope = computed(() => draft.value?.request);
const baseline = computed(() => draft.value?.baseline_id);
const canResume = computed(() => timing.value !== null &&
  ["idle_warning", "expired", "not_acquired"].includes(timing.value));
const canClear = computed(() => timing.value === "changed" || timing.value === "closed");

function setDraft(value: BlindCountDraft | null) {
  draft.value = value;
  emit("has-draft", value !== null);
}

function canAct() {
  return current && !busy.value && !storageError.value && sessionVerified.value;
}

function report(e: unknown) {
  if (!current) return;
  error.value = e instanceof ApiError ? e.code : "unknown";
  if (error.value === "authentication_required") {
    sessionVerified.value = false;
    emit("session-changed");
  }
}

function keep(value: BlindCountDraft) {
  try {
    storeBlindCountDraft(sessionStorage, props.login, value);
    setDraft(value);
    return true;
  } catch {
    storageError.value = true;
    return false;
  }
}

function localStart() {
  if (!canAct() || !props.scope || draft.value) return;
  const scope = props.scope;
  if (!isBlindCountId(scope.location_id) || !isBlindCountId(scope.product_id)) {
    error.value = "validation_error";
    return;
  }
  try {
    const request = {
      company_id: props.companyId, location_id: scope.location_id, product_id: scope.product_id,
      operation_reference: newOperationRef(),
    };
    if (!keep({ request })) return;
    savedScope.value = scope;
    void start();
  } catch {
    storageError.value = true;
  }
}

async function start() {
  const saved = draft.value;
  if (!canAct() || !saved || saved.baseline_id) return;
  ++statusRevision;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.startBlindCount(saved.request);
    if (!current) return;
    if (!isBlindCountId(result.baseline_id)) throw new ApiError("unknown", 0, "Invalid baseline");
    if (keep({ request: saved.request, baseline_id: result.baseline_id })) timing.value = result.state;
  } catch (e) {
    report(e);
    // Explicit validation/permission/lease conflicts roll back the start. Keep
    // uncertain requests so a retry after reload still uses the same reference.
    if (current && e instanceof ApiError && [
      "validation_error", "idempotency_conflict", "count_lease_busy", "count_discrepancy_pending", "count_baseline_changed",
    ].includes(e.code)) {
      try {
        sessionStorage.removeItem(blindCountDraftKey(props.companyId, props.login));
        setDraft(null);
        savedScope.value = null;
      } catch {
        storageError.value = true;
      }
    }
  } finally {
    if (current) busy.value = false;
  }
}

async function checkStatus() {
  const id = baseline.value;
  if (!id || busy.value || !sessionVerified.value || document.hidden) return;
  const revision = ++statusRevision;
  try {
    const { state } = await api.blindCountStatus({ company_id: props.companyId, baseline_id: id });
    if (revision !== statusRevision) return;
    timing.value = state;
    error.value = "";
  } catch (e) {
    if (revision !== statusRevision) return;
    timing.value = null;
    report(e);
  }
}

async function checkSession() {
  if (document.hidden || !current) return;
  const revision = ++statusRevision;
  sessionVerified.value = false;
  try {
    const context = await api.context(props.companyId);
    if (revision !== statusRevision) return;
    if (context.user.login !== props.login || context.company_id !== props.companyId || context.blind_count_workspace !== true) {
      emit("session-changed");
      return;
    }
    sessionVerified.value = true;
    if (draft.value && !savedScope.value) void restoreScope();
    await checkStatus();
  } catch (e) {
    if (revision === statusRevision) report(e);
  }
}

async function restoreScope() {
  const scope = recoveryScope.value;
  if (!scope || !sessionVerified.value || !current) return;
  try {
    const shown = await api.previewBlindCount({ company_id: scope.company_id, location_id: scope.location_id, product_id: scope.product_id });
    if (current && recoveryScope.value === scope && shown.location_id === scope.location_id && shown.product_id === scope.product_id) {
      savedScope.value = shown;
    }
  } catch (e) {
    if (current && recoveryScope.value === scope) report(e);
  }
}

async function resume() {
  const id = baseline.value;
  if (!id || !canResume.value || !canAct()) return;
  ++statusRevision;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.resumeBlindCount({ company_id: props.companyId, baseline_id: id });
    if (current) timing.value = result.state;
  } catch (e) {
    if (current && e instanceof ApiError && e.code === "count_baseline_changed") timing.value = "changed";
    if (current && e instanceof ApiError && e.code === "count_lease_closed") timing.value = "closed";
    report(e);
  } finally {
    if (current) busy.value = false;
  }
}

function clearFinished() {
  if (!canAct() || !canClear.value) return;
  try {
    sessionStorage.removeItem(blindCountDraftKey(props.companyId, props.login));
    ++statusRevision;
    setDraft(null);
    timing.value = null;
    savedScope.value = null;
    error.value = "";
  } catch {
    storageError.value = true;
  }
}

function visibility() {
  if (document.hidden) {
    ++statusRevision;
    sessionVerified.value = false;
  } else {
    void checkSession();
  }
}

onMounted(() => {
  try {
    setDraft(loadBlindCountDraft(sessionStorage, props.companyId, props.login));
    if (draft.value) {
      void restoreScope();
      void checkStatus();
    }
  } catch {
    storageError.value = true;
  }
  interval = setInterval(() => { void checkStatus(); }, 30_000);
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("focus", checkSession);
  window.addEventListener("online", checkSession);
});

onBeforeUnmount(() => {
  current = false;
  ++statusRevision;
  clearInterval(interval);
  document.removeEventListener("visibilitychange", visibility);
  window.removeEventListener("focus", checkSession);
  window.removeEventListener("online", checkSession);
});
</script>

<template>
  <div class="space-y-3" data-test="blind-count-start-panel">
    <p v-if="storageError" role="alert" data-test="blind-count-storage-error">{{ t("blindCountStorageError") }}</p>
    <template v-else-if="!sessionVerified">
      <button type="button" :class="buttonClass" @click="checkSession">{{ t("blindCountVerifySession") }}</button>
    </template>
    <template v-else-if="draft">
      <p v-if="savedScope" data-test="blind-count-recovery-scope">{{ savedScope.location_code }} · {{ savedScope.sku }}</p>
      <template v-if="baseline">
        <p role="status" data-test="blind-count-state">{{ t(timing ? "blindCountState." + timing : "blindCountChecking") }}</p>
        <button v-if="canResume" type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-resume" @click="resume">{{ t("blindCountResume") }}</button>
        <button v-else-if="canClear" type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-clear" @click="clearFinished">{{ t("blindCountClear") }}</button>
        <button v-else-if="!timing && error" type="button" :class="buttonClass" data-test="blind-count-check" @click="checkStatus">{{ t("retry") }}</button>
      </template>
      <template v-else>
        <p role="status">{{ t("blindCountStartPending") }}</p>
        <button type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-retry-start" @click="start">{{ t("retry") }}</button>
      </template>
    </template>
    <button v-else-if="scope" type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-start" @click="localStart">{{ t("blindCountStart") }}</button>
    <p v-if="error && sessionVerified" role="alert" data-test="blind-count-start-error">{{ t("errors." + error) }}</p>
  </div>
</template>
