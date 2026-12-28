<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, ApiError, type AssemblyInspection, type AssemblyInspectionRequest } from "./api";
import { t } from "./i18n";

const emit = defineEmits<{changed: []}>();
const props = defineProps<{ companyId: string; orderId: string }>();
const inspection = ref<AssemblyInspection | null>(null);
const failed = ref(false);
const loading = ref(false);
const inspectionChecks = ["power_on_self_test", "hardware_detection", "memory", "storage", "temperatures", "stability", "visual"] as const;
const newChecks = () => inspectionChecks.map(check => ({ check, result: "" as "pass" | "fail" | "", evidence_reference: "" }));
const checks = ref(newChecks());
const deviceSerial = ref("");
const recording = ref(false);
const saving = ref(false);
const saveError = ref("");
const confirmed = ref("");
const pending = ref<AssemblyInspectionRequest | null>(null);
const differentLabel = computed(() => recording.value && !!inspection.value?.latest
  && inspection.value.latest.device_serial !== deviceSerial.value);
const staleEvidence = computed(() => {
  const previous = inspection.value?.latest;
  if (!previous || previous.passed || !checks.value.every(row => row.result === "pass")) return false;
  const old = new Set(previous.checks.map(row => row.evidence_reference.toLowerCase()));
  return checks.value.some(row => old.has(row.evidence_reference.toLowerCase()));
});
const valid = computed(() => !staleEvidence.value && !differentLabel.value && /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/.test(deviceSerial.value) && checks.value.every(row =>
  !!row.result && /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/.test(row.evidence_reference)));

function start() {
  if (saving.value || loading.value || pending.value || !inspection.value?.can_record) return;
  checks.value = newChecks();
  deviceSerial.value = inspection.value.latest?.device_serial ?? "";
  saveError.value = "";
  recording.value = true;
}

async function submit() {
  if (saving.value || loading.value || !pending.value) return;
  saveError.value = "";
  saving.value = true;
  try {
    const result = await api.recordAssemblyInspection(pending.value);
    if (!result?.inspection_id) throw new ApiError("server", 502, "Missing inspection confirmation.");
    confirmed.value = result.inspection_id;
    emit("changed");
    pending.value = null;
    recording.value = false;
    await load();
  } catch (error) {
    const failure = error as ApiError;
    saveError.value = failure.code ?? "unknown";
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["authentication_required", "permission_denied"].includes(failure.code)) pending.value = null;
  } finally {
    saving.value = false;
  }
}

function record() {
  if (!recording.value || !inspection.value?.can_record || !valid.value || pending.value || loading.value || saving.value) return;
  confirmed.value = "";
  pending.value = { company_id: props.companyId, order_id: props.orderId, device_serial: deviceSerial.value,
    operation_reference: crypto.randomUUID(), checks: checks.value.map(row => ({
      check: row.check, result: row.result === "pass" ? "pass" : "fail", evidence_reference: row.evidence_reference,
    })) };
  return submit();
}

async function load() {
  if (loading.value) return;
  loading.value = true;
  failed.value = false;
  try {
    inspection.value = await api.latestAssemblyInspection(props.companyId, props.orderId);
  } catch {
    inspection.value = null;
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
</script>

<template>
  <section class="mt-3 space-y-2 rounded border border-slate-300 p-3 dark:border-slate-600"
    data-test="assembly-inspection-status" :aria-busy="loading">
    <h3 class="font-semibold" tabindex="-1" data-test="assembly-inspection-heading">{{ t("buildInspectionTitle") }}</h3>
    <p v-if="failed" role="alert">{{ t("buildInspectionReadError") }}</p>
    <template v-else-if="inspection">
      <p v-if="inspection.work_order"><bdi class="code">{{ inspection.work_order }}</bdi></p>
      <p v-if="!inspection.latest" role="status">{{ t("buildInspectionAbsent") }}</p>
      <template v-else>
        <p role="status">{{ t(inspection.latest.passed ? "buildInspectionPassed" : "buildInspectionFailed") }}</p>
        <p>{{ t("buildInspectionScannedLabel") }} <bdi class="code">{{ inspection.latest.device_serial }}</bdi></p>
        <p data-test="assembly-inspection-serial-status">{{ t("buildInspectionSerial." + (inspection.latest.serial_status ?? "unverified")) }}</p>
        <p class="break-all"><bdi class="code">{{ inspection.latest.inspection_id }}</bdi></p>
        <ul class="space-y-1" data-test="assembly-inspection-checks">
          <li v-for="row in inspection.latest.checks" :key="row.check">
            {{ t("buildInspectionCheck." + row.check) }} · {{ t(row.result === "pass" ? "buildInspectionCheckPass" : "buildInspectionCheckFail") }}
            · <bdi class="code">{{ row.evidence_reference }}</bdi>
          </li>
        </ul>
      </template>
    </template>
    <p v-if="confirmed" role="status" data-test="assembly-inspection-confirmed">{{ t("buildInspectionSaved") }} <bdi>{{ confirmed }}</bdi></p>
    <p v-if="saveError" role="alert">{{ t("errors." + saveError) }}</p>
    <button v-if="pending && !saving" type="button" class="min-h-11 rounded border px-3"
      data-test="assembly-inspection-retry" @click="submit">{{ t("buildInspectionRetry") }}</button>
    <div v-if="differentLabel" class="space-y-2">
      <p role="alert" data-test="assembly-inspection-label-conflict">{{ t("buildInspectionLabelConflict") }}</p>
      <button type="button" class="min-h-11 rounded border px-3"
        :disabled="saving || loading || !!pending || !inspection?.can_record"
        data-test="assembly-inspection-restart" @click="start">{{ t("buildInspectionRestartLabel") }}</button>
    </div>
    <form v-if="recording" autocomplete="off" data-test="assembly-inspection-form" @submit.prevent="record">
      <fieldset :disabled="saving || loading || !!pending || !inspection?.can_record || differentLabel" class="space-y-2">
        <legend class="font-medium">{{ t("buildInspectionRecord") }}</legend>
        <p>{{ t("buildInspectionEvidenceOnly") }}</p>
        <p v-if="staleEvidence" data-test="assembly-inspection-fresh-evidence" role="alert">{{ t("buildInspectionFreshEvidence") }}</p>
        <label class="block">{{ t("buildInspectionScannedLabel") }}
          <input v-model.trim="deviceSerial" class="block min-h-11 w-full rounded border px-3" required maxlength="80"
            :readonly="!!inspection?.latest" data-test="assembly-inspection-serial" dir="ltr">
        </label>
        <div v-for="row in checks" :key="row.check" :data-check="row.check" class="grid gap-2 sm:grid-cols-2">
          <label>{{ t("buildInspectionCheck." + row.check) }}
            <select v-model="row.result" class="block min-h-11 w-full rounded border px-3" required data-test="assembly-inspection-result">
              <option value="">–</option>
              <option value="pass">{{ t("buildInspectionCheckPass") }}</option>
              <option value="fail">{{ t("buildInspectionCheckFail") }}</option>
            </select>
          </label>
          <label>{{ t("buildInspectionEvidence") }}
            <input v-model.trim="row.evidence_reference" class="block min-h-11 w-full rounded border px-3"
              required maxlength="80" data-test="assembly-inspection-evidence" dir="ltr">
          </label>
        </div>
        <button :disabled="!valid" class="min-h-11 rounded border px-3" data-test="assembly-inspection-save">{{ t("buildInspectionSave") }}</button>
        <button type="button" class="ms-2 min-h-11 rounded border px-3" @click="recording = false">{{ t("cancel") }}</button>
      </fieldset>
    </form>
    <button v-if="inspection?.can_record && !recording" type="button" class="min-h-11 rounded border px-3"
      :disabled="loading || saving || !!pending" data-test="assembly-inspection-record" @click="start">{{ t("buildInspectionRecord") }}</button>
    <button type="button" class="min-h-11 rounded border border-slate-500 px-3" :disabled="loading || saving"
      data-test="assembly-inspection-refresh" @click="load">{{ t("buildInspectionRefresh") }}</button>
  </section>
</template>
