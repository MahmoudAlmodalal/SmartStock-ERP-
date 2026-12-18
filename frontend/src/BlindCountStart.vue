<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import BlindCountReview from "./BlindCountReview.vue";
import BlindRecount from "./BlindRecount.vue";
import BlindCountScopeCard from "./BlindCountScopeCard.vue";
import { api, ApiError, type BlindCountScope, type BlindCountState, type BlindRecountLookup } from "./api";
import { blindCountDraftKey, blindRecountDraftKey, blindRecountHandoffKey, isBlindCountId, loadBlindCountDraft, loadBlindRecountHandoff, observedUnits, storeBlindCountDraft, type BlindCountDraft } from "./blind-count-draft";
import { t } from "./i18n";
import { newOperationRef } from "./pending";

const props = defineProps<{ companyId: string; login: string; scope: BlindCountScope | null; buttonClass: string; reviewEnabled?: boolean }>();
const emit = defineEmits<{ "session-changed": []; "has-draft": [present: boolean] }>();
const draft = ref<BlindCountDraft | null>(null);
const savedScope = ref<BlindCountScope | null>(null);
const timing = ref<BlindCountState | null>(null);
const error = ref("");
const storageError = ref(false);
const busy = ref(false);
const confirmedHere = ref("");
const sessionVerified = ref(true);
const recountClear = ref(false);
const handoffId = ref<string | null>(null);
const handoffLeave = ref(false);
const lookupState = ref<Exclude<BlindRecountLookup, { state: "required" }>["state"] | null>(null);
const lookupBusy = ref(false);
const handoffKey = blindRecountHandoffKey(props.companyId, props.login);
let lookupRevision = 0;

let current = true;
let statusRevision = 0;
let sessionRead: number | undefined;
let workspaceAway = false;
let interval: ReturnType<typeof setInterval>;
const recoveryScope = computed(() => draft.value?.request);
const baseline = computed(() => draft.value?.baseline_id);
const canResume = computed(() => timing.value !== null &&
  ["idle_warning", "expired", "not_acquired"].includes(timing.value));
const receipt = computed(() => confirmedHere.value || draft.value?.attempt_id);
const pendingSave = computed(() => draft.value?.pending_save);
const hasLiveLease = computed(() => timing.value === "active" || timing.value === "idle_warning");
const canClear = computed(() => !pendingSave.value && (timing.value === "changed" || timing.value === "closed"));
const observed = computed(() => draft.value?.observed ?? "");
const quantity = computed(() => observedUnits(observed.value));
watch([receipt, sessionVerified], () => { recountClear.value = false; }, { flush: "sync" });
watch([() => props.scope, sessionVerified], () => {
  ++lookupRevision;
  lookupBusy.value = false;
  lookupState.value = null;
  handoffLeave.value = false;
}, { flush: "sync" });
watch([draft, handoffId], () => emit("has-draft", !!(draft.value || handoffId.value)), { flush: "sync" });

function setDraft(value: BlindCountDraft | null) {
  draft.value = value;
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

const validLeaseState = (state: unknown): state is BlindCountState =>
  typeof state === "string" && ["active", "idle_warning", "expired", "not_acquired", "closed", "changed"].includes(state);
const validStartLeaseState = (state: unknown): boolean => validLeaseState(state) && state !== "changed";

function localStart() {
  if (!canAct() || !props.scope || draft.value || handoffId.value || lookupBusy.value
    || (lookupState.value && lookupState.value !== "not_required")) return;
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

async function findHandoff() {
  const target = props.scope;
  if (!target || !canAct() || draft.value || handoffId.value || lookupBusy.value) return;
  const revision = ++lookupRevision;
  lookupBusy.value = true;
  lookupState.value = null;
  error.value = "";
  try {
    const result = await api.findBlindRecount({
      company_id: props.companyId, location_id: target.location_id, product_id: target.product_id,
    });
    if (!current || revision !== lookupRevision || props.scope !== target || draft.value) return;
    if (result.state !== "required") {
      lookupState.value = result.state;
      return;
    }
    if (!isBlindCountId(result.baseline_id) || result.scope.location_id !== target.location_id
      || result.scope.warehouse_id !== target.warehouse_id || result.scope.product_id !== target.product_id) {
      throw new ApiError("unknown", 0, "The recount scope no longer matches the selection.");
    }
    try {
      sessionStorage.setItem(handoffKey, result.baseline_id);
      handoffId.value = result.baseline_id;
    } catch {
      storageError.value = true;
    }
  } catch (e) {
    if (revision === lookupRevision) report(e);
  } finally {
    if (current && revision === lookupRevision) lookupBusy.value = false;
  }
}

function leaveHandoff() {
  if (!handoffId.value || !handoffLeave.value || !canAct()) return;
  try {
    sessionStorage.removeItem(handoffKey);
    handoffId.value = null;
    handoffLeave.value = false;
    // Do not discard an unsent recount draft; the same scope can reopen it.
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
    if (!isBlindCountId(result?.baseline_id) || !validStartLeaseState(result.state)) {
      throw new ApiError("server", 502, "Invalid count start acknowledgement.");
    }
    if (keep({ request: saved.request, baseline_id: result.baseline_id })) {
      timing.value = result.state;
    }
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
  if (!id || receipt.value || busy.value || !sessionVerified.value || document.hidden) return;
  const revision = ++statusRevision;
  try {
    const { state } = await api.blindCountStatus({ company_id: props.companyId, baseline_id: id });
    if (revision !== statusRevision) return;
    if (!validLeaseState(state)) throw new ApiError("server", 502, "Invalid count lease status.");
    timing.value = state;
    error.value = "";
  } catch (e) {
    if (revision !== statusRevision) return;
    timing.value = null;
    report(e);
  }
}

async function checkSession() {
  if (document.hidden || !current || sessionRead === statusRevision) return;
  const revision = ++statusRevision;
  sessionRead = revision;
  sessionVerified.value = false;
  try {
    const context = await api.context(props.companyId);
    if (revision !== statusRevision) return;
    if (context.user.login !== props.login || context.company_id !== props.companyId || context.blind_count_workspace !== true
      || (context.blind_count_review === true) !== (props.reviewEnabled === true)) {
      emit("session-changed");
      return;
    }
    sessionVerified.value = true;
    if (draft.value && !savedScope.value) void restoreScope();
    await checkStatus();
  } catch (e) {
    if (revision === statusRevision) report(e);
  } finally {
    if (sessionRead === revision) sessionRead = undefined;
  }
}

async function restoreScope() {
  const scope = recoveryScope.value;
  if (!scope || !sessionVerified.value || !current) return;
  try {
    const shown = await api.previewBlindCount({ company_id: scope.company_id, location_id: scope.location_id, product_id: scope.product_id });
    if (current && recoveryScope.value === scope && shown.location_id === scope.location_id && shown.product_id === scope.product_id && shown.unit_code === "pcs" && shown.warehouse_name) {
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
    if (current && result?.state !== "active") {
      timing.value = null;
      throw new ApiError("server", 502, "The count lease was not confirmed.");
    }
    if (current) timing.value = result.state;
  } catch (e) {
    if (current && e instanceof ApiError && e.code === "count_baseline_changed") timing.value = "changed";
    if (current && e instanceof ApiError && e.code === "count_lease_closed") timing.value = "closed";
    report(e);
  } finally {
    if (current) busy.value = false;
  }
}

function changeObserved(event: Event) {
  const saved = draft.value;
  if (!saved?.baseline_id || receipt.value || pendingSave.value || !hasLiveLease.value || !canAct()) return;
  const seen = (event.target as HTMLInputElement).value;
  if (seen.length <= 16) keep({ ...saved, observed: seen });
}

function prepareSave() {
  const saved = draft.value;
  if (!saved?.baseline_id || receipt.value || pendingSave.value || !hasLiveLease.value || !canAct() || quantity.value === null) return;
  try {
    const reference = newOperationRef();
    if (reference === saved.request.operation_reference) throw new Error("Duplicate local reference");
    if (keep({ ...saved, pending_save: { operation_reference: reference, quantity: quantity.value } })) void sendSave();
  } catch {
    storageError.value = true;
  }
}

async function sendSave() {
  const saved = draft.value;
  if (!saved?.baseline_id || !saved.pending_save || receipt.value || !canAct()) return;
  ++statusRevision;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.saveFirstBlindCount({
      company_id: props.companyId, baseline_id: saved.baseline_id,
      operation_reference: saved.pending_save.operation_reference, quantity: saved.pending_save.quantity,
    });
    if (!current) return;
    if (!isBlindCountId(result.attempt_id)) throw new ApiError("unknown", 0, "Invalid count receipt");
    confirmedHere.value = result.attempt_id;
    timing.value = "closed";
    keep({ request: saved.request, baseline_id: saved.baseline_id, attempt_id: result.attempt_id });
  } catch (e) {
    if (current && e instanceof ApiError) {
      if (e.code === "count_lease_expired") timing.value = "expired";
      if (e.code === "count_lease_required") timing.value = "not_acquired";
      if (e.code === "count_baseline_changed" || e.code === "count_baseline_superseded") {
        // The server checks a previously recorded exact save before rejecting a stale baseline.
        timing.value = "changed";
        const { pending_save: _, ...unsent } = saved;
        keep(unsent);
      }
    }
    report(e);
  } finally {
    if (current) busy.value = false;
  }
}

function clearFinished() {
  if (!canAct() || (receipt.value ? !recountClear.value : !canClear.value)) return;
  try {
    if (baseline.value) sessionStorage.removeItem(blindRecountDraftKey(props.companyId, props.login, baseline.value));
    sessionStorage.removeItem(blindCountDraftKey(props.companyId, props.login));
    ++statusRevision;
    setDraft(null);
    confirmedHere.value = "";
    timing.value = null;
    savedScope.value = null;
    error.value = "";
  } catch {
    storageError.value = true;
  }
}

function suspendWorkspace() {
  if (!current || workspaceAway) return;
  workspaceAway = true;
  ++statusRevision;
  sessionVerified.value = false;
}

function resumeWorkspace() {
  if (!workspaceAway || document.hidden || !current) return;
  workspaceAway = false;
  void checkSession();
}

function visibility() {
  if (document.hidden) suspendWorkspace();
  else resumeWorkspace();
}

function recheckSession() {
  if (workspaceAway) resumeWorkspace();
  else void checkSession();
}

onMounted(() => {
  try {
    setDraft(loadBlindCountDraft(sessionStorage, props.companyId, props.login));
    if (!draft.value) handoffId.value = loadBlindRecountHandoff(sessionStorage, handoffKey);
    if (draft.value) {
      void restoreScope();
      void checkStatus();
    }
  } catch {
    storageError.value = true;
  }
  interval = setInterval(() => { void checkStatus(); }, 30_000);
  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("pagehide", suspendWorkspace);
  window.addEventListener("pageshow", resumeWorkspace);
  window.addEventListener("focus", recheckSession);
  window.addEventListener("online", recheckSession);
  if (document.hidden) suspendWorkspace();
});

onBeforeUnmount(() => {
  current = false;
  ++statusRevision;
  ++lookupRevision;
  clearInterval(interval);
  document.removeEventListener("visibilitychange", visibility);
  window.removeEventListener("pagehide", suspendWorkspace);
  window.removeEventListener("pageshow", resumeWorkspace);
  window.removeEventListener("focus", recheckSession);
  window.removeEventListener("online", recheckSession);
});
</script>

<template>
  <div class="space-y-3" data-test="blind-count-start-panel">
    <p v-if="receipt && sessionVerified" role="status" data-test="blind-count-recorded">{{ t("blindCountRecorded") }}</p>
    <p v-if="storageError" role="alert" data-test="blind-count-storage-error">{{ t("blindCountStorageError") }}</p>
    <template v-else-if="!sessionVerified">
      <button type="button" :class="buttonClass" @click="checkSession">{{ t("blindCountVerifySession") }}</button>
    </template>
    <template v-else-if="handoffId">
      <BlindRecount :key="handoffId" :company-id="companyId" :login="login" :baseline-id="handoffId" :button-class="buttonClass"
        @leave-ready="handoffLeave = $event" @session-changed="emit('session-changed')" />
      <button v-if="handoffLeave" type="button" :class="buttonClass" data-test="blind-count-leave-handoff" @click="leaveHandoff">{{ t("blindRecountLeave") }}</button>
    </template>
    <template v-else-if="draft">
      <BlindCountScopeCard v-if="savedScope && !receipt" :scope="savedScope" data-test="blind-count-recovery-scope" />
      <template v-if="receipt && baseline">
        <BlindRecount :key="baseline" :company-id="companyId" :login="login" :baseline-id="baseline" :button-class="buttonClass"
          @clear-ready="recountClear = $event" @session-changed="emit('session-changed')" />
        <button v-if="recountClear" type="button" :class="buttonClass" data-test="blind-count-clear" @click="clearFinished">{{ t("blindCountClear") }}</button>
      </template>
      <template v-else-if="baseline">
        <p role="status" data-test="blind-count-state" :data-state="timing ?? 'checking'">{{ t(timing ? "blindCountState." + timing : "blindCountChecking") }}</p>
        <button v-if="canResume" type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-resume" @click="resume">{{ t("blindCountResume") }}</button>
        <button v-else-if="canClear" type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-clear" @click="clearFinished">{{ t("blindCountClear") }}</button>
        <button v-else-if="!timing && error" type="button" :class="buttonClass" data-test="blind-count-check" @click="checkStatus">{{ t("retry") }}</button>
        <form v-if="hasLiveLease && !pendingSave" class="space-y-3" @submit.prevent="prepareSave">
          <label class="block">{{ t("blindCountObserved") }}
            <input :value="observed" type="text" inputmode="numeric" maxlength="16" autocomplete="off"
              class="mt-1 block min-h-11 rounded border border-slate-400 px-3 dark:bg-slate-800"
              data-test="blind-count-observed" :disabled="busy" @input="changeObserved">
          </label>
          <p v-if="observed && quantity === null" role="alert">{{ t("blindCountWholeUnits") }}</p>
          <button type="submit" :class="buttonClass" :disabled="busy || quantity === null" data-test="blind-count-save">{{ t("blindCountSave") }}</button>
        </form>
        <div v-else-if="pendingSave" class="space-y-2">
          <p role="status">{{ t("blindCountSavePending") }}</p>
          <button type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-retry-save" @click="sendSave">{{ t("blindCountRetrySave") }}</button>
        </div>
      </template>
      <template v-else>
        <p role="status">{{ t("blindCountStartPending") }}</p>
        <button type="button" :class="buttonClass" :disabled="busy" data-test="blind-count-retry-start" @click="start">{{ t("retry") }}</button>
      </template>
    </template>
    <template v-else-if="scope">
      <div class="flex flex-wrap gap-2">
        <button v-if="!lookupState || lookupState === 'not_required'" type="button" :class="buttonClass" :disabled="busy || lookupBusy"
          data-test="blind-count-start" @click="localStart">{{ t("blindCountStart") }}</button>
        <button type="button" :class="buttonClass" :disabled="busy || lookupBusy" data-test="blind-count-find-recount" @click="findHandoff">{{ t("blindRecountFind") }}</button>
      </div>
      <p v-if="lookupBusy" role="status">{{ t("blindCountChecking") }}</p>
      <p v-else-if="lookupState" role="status" data-test="blind-count-lookup-state">{{ t("blindRecountLookup." + lookupState) }}</p>
      <BlindCountReview v-if="reviewEnabled" :company-id="companyId" :scope="scope" :button-class="buttonClass"
        @session-changed="emit('session-changed')" />
    </template>
    <p v-if="error && sessionVerified" role="alert" data-test="blind-count-start-error">{{ t("errors." + error) }}</p>
  </div>
</template>
