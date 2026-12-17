<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import BlindCountScopeCard from "./BlindCountScopeCard.vue";
import { api, ApiError, type BlindRecountReadiness } from "./api";
import { blindRecountDraftKey, isBlindCountId, loadBlindRecountDraft, observedUnits, type BlindRecountDraft } from "./blind-count-draft";
import { t } from "./i18n";
import { newOperationRef } from "./pending";

const props = defineProps<{ companyId: string; login: string; baselineId: string; buttonClass: string }>();
const emit = defineEmits<{ "session-changed": []; "clear-ready": [ready: boolean]; "leave-ready": [ready: boolean] }>();
const key = blindRecountDraftKey(props.companyId, props.login, props.baselineId);
const refScope = { company_id: props.companyId, baseline_id: props.baselineId };
const draft = ref<BlindRecountDraft | null>(null);
const readiness = ref<BlindRecountReadiness | null>(null);
const busy = ref(false);
const error = ref("");
const storageError = ref(false);
const confirmedHere = ref("");
const checking = ref(false);
let active = true;
let revision = 0;
let recheckOnReturn = false;
const quantity = computed(() => observedUnits(draft.value?.observed ?? ""));
const receipt = computed(() => confirmedHere.value || draft.value?.attempt_id);
const canClear = computed(() => !busy.value && !storageError.value && !draft.value?.pending &&
  (!!receipt.value || ["not_required", "recorded", "changed", "superseded"].includes(readiness.value?.state ?? "")));
const canLeave = computed(() => !busy.value && !storageError.value && !draft.value?.pending && !checking.value);
watch(canLeave, value => emit("leave-ready", value), { immediate: true, flush: "sync" });
watch(canClear, value => emit("clear-ready", value), { immediate: true, flush: "sync" });

function keep(value: BlindRecountDraft) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
    draft.value = value;
    return true;
  } catch {
    storageError.value = true;
    return false;
  }
}

function report(e: unknown) {
  error.value = e instanceof ApiError ? e.code : "unknown";
  if (error.value === "authentication_required") emit("session-changed");
}

async function refresh() {
  if (!active || busy.value || checking.value || receipt.value || document.hidden) return;
  const epoch = ++revision;
  checking.value = true;
  readiness.value = null;
  error.value = "";
  try {
    const status = await api.blindRecountStatus(refScope);
    if (epoch === revision && active) readiness.value = status;
  } catch (e) {
    if (epoch === revision && active) report(e);
  } finally {
    if (epoch === revision && active) checking.value = false;
  }
}

function begin() {
  if (readiness.value?.state !== "required" || draft.value || storageError.value) return;
  keep({ observed: "" });
}

function change(event: Event) {
  if (!draft.value || draft.value.pending || receipt.value || busy.value || readiness.value?.state !== "required") return;
  const entered = (event.target as HTMLInputElement).value;
  if (entered.length <= 16) keep({ observed: entered });
}

function prepareSave() {
  if (!draft.value || draft.value.pending || receipt.value || busy.value || storageError.value
    || readiness.value?.state !== "required" || quantity.value === null) return;
  try {
    const pending = { operation_reference: newOperationRef(), quantity: quantity.value };
    if (keep({ observed: draft.value.observed, pending })) void save();
  } catch {
    storageError.value = true;
  }
}

async function save() {
  const saved = draft.value;
  if (!saved?.pending || receipt.value || busy.value || storageError.value) return;
  ++revision;
  checking.value = false;
  busy.value = true;
  error.value = "";
  try {
    const result = await api.saveBlindRecount({ ...refScope, ...saved.pending });
    if (!active) return;
    if (!isBlindCountId(result.attempt_id)) throw new ApiError("unknown", 0, "Invalid recount receipt");
    confirmedHere.value = result.attempt_id;
    keep({ observed: "", attempt_id: result.attempt_id });
  } catch (e) {
    if (!active) return;
    if (e instanceof ApiError) {
      const states: Partial<Record<ApiError["code"], "changed" | "superseded" | "recorded" | "not_required">> = {
        count_baseline_changed: "changed", count_baseline_superseded: "superseded",
        count_attempt_exists: "recorded", count_recount_unavailable: "not_required",
      };
      const definitive = states[e.code];
      // The server checks exact replay first; these responses rule out this pending write.
      if (definitive) {
        readiness.value = { state: definitive };
        keep({ observed: saved.observed });
      }
    }
    report(e);
  } finally {
    if (active) busy.value = false;
  }
}

function suspendReadiness() {
  if (!active || busy.value || receipt.value || draft.value?.pending) return;
  recheckOnReturn = true;
  ++revision;
  readiness.value = null;
  checking.value = false;
  error.value = "";
}

async function resumeReadiness() {
  if (!active || !recheckOnReturn || document.hidden) return;
  const epoch = revision;
  // Parent scope changes settle before we reuse the retained recount.
  await nextTick();
  if (!active || !recheckOnReturn || epoch !== revision || document.hidden
    || busy.value || receipt.value || draft.value?.pending) return;
  recheckOnReturn = false;
  void refresh();
}

function checkVisibility() {
  if (document.hidden) suspendReadiness();
  else void resumeReadiness();
}

onMounted(() => {
  try {
    draft.value = loadBlindRecountDraft(sessionStorage, key);
  } catch {
    storageError.value = true;
  }
  document.addEventListener("visibilitychange", checkVisibility);
  window.addEventListener("pagehide", suspendReadiness);
  window.addEventListener("pageshow", resumeReadiness);
  if (document.hidden) suspendReadiness();
  else void refresh();
});

onBeforeUnmount(() => {
  active = false;
  ++revision;
  document.removeEventListener("visibilitychange", checkVisibility);
  window.removeEventListener("pagehide", suspendReadiness);
  window.removeEventListener("pageshow", resumeReadiness);
});
</script>

<template>
  <section class="space-y-3 border-t border-slate-300 pt-3 dark:border-slate-700" data-test="blind-recount">
    <p v-if="receipt" role="status" data-test="blind-recount-recorded">{{ t("blindRecountRecorded") }}</p>
    <p v-if="storageError" role="alert">{{ t("blindCountStorageError") }}</p>
    <template v-else-if="!receipt">
      <div v-if="draft?.pending" class="space-y-2">
        <p role="status">{{ t("blindRecountSavePending") }}</p>
        <button type="button" :class="buttonClass" :disabled="busy" data-test="blind-recount-retry" @click="save">{{ t("blindCountRetrySave") }}</button>
      </div>
      <template v-else-if="readiness?.state === 'required'">
        <p role="status">{{ t("blindRecountRequired") }}</p>
        <BlindCountScopeCard :scope="readiness.scope" data-test="blind-recount-scope" />
        <button v-if="!draft" type="button" :class="buttonClass" data-test="blind-recount-begin" @click="begin">{{ t("blindRecountBegin") }}</button>
        <form v-else class="space-y-3" @submit.prevent="prepareSave">
          <label class="block">{{ t("blindRecountObserved") }}
            <input :value="draft.observed" type="text" inputmode="numeric" maxlength="16" autocomplete="off"
              class="mt-1 block min-h-11 rounded border border-slate-400 px-3 dark:bg-slate-800"
              data-test="blind-recount-observed" @input="change">
          </label>
          <p v-if="draft.observed && quantity === null" role="alert">{{ t("blindCountWholeUnits") }}</p>
          <button type="submit" :class="buttonClass" :disabled="busy || quantity === null" data-test="blind-recount-save">{{ t("blindRecountSave") }}</button>
        </form>
      </template>
      <p v-else-if="readiness?.state === 'recorded'" role="status">{{ t("blindRecountAlreadyRecorded") }}</p>
      <p v-else-if="readiness?.state === 'changed' || readiness?.state === 'superseded'" role="alert">{{ t("blindRecountStale") }}</p>
      <p v-else-if="checking" role="status">{{ t("blindCountChecking") }}</p>
      <div v-if="error" role="alert" data-test="blind-recount-error">
        <p>{{ t("errors." + error) }}</p>
        <button v-if="!readiness && !draft?.pending" type="button" :class="buttonClass" @click="refresh">{{ t("retry") }}</button>
      </div>
    </template>
  </section>
</template>
