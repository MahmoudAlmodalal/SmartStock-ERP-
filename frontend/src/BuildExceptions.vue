<script setup lang="ts">
import LabelButton from "./LabelButton.vue";
import { computed, ref, watch } from "vue";
import { api, type Build } from "./api";
import { t } from "./i18n";

const props = defineProps<{
  companyId: string;
  build: Build;
  busy: boolean;
  run: (action: () => Promise<unknown>) => Promise<void>;
}>();
const scans = ref("");
const scanned = computed(() => scans.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean));
const matches = computed(() => {
  const expected = [...(props.build.reserved_serials ?? [])].sort();
  return expected.length === scanned.value.length && [...scanned.value].sort().every((s, i) => s === expected[i]);
});
const selected = ref("");
const serial = ref("");
const reason = ref("");
const inspected = ref(false);
const returnContents = computed(() => JSON.stringify([
  props.companyId, props.build.work_order, props.build.status, props.build.can_cancel, props.build.return_revision,
  props.build.components.map(part =>
    JSON.stringify([part.item_code, part.quantity, [...part.serials].sort()])).sort(),
]));
watch(returnContents, () => { inspected.value = false; }, { flush: "sync" });
const cancelling = ref(false);
const part = computed(() => props.build.components.find((c) => c.item_code === selected.value));
const failed = computed(() => props.build.failures.at(-1));
const sku = (item: string) => props.build.skus?.[item] ?? item;
const request = () => ({ company_id: props.companyId, work_order: props.build.work_order });
const scope = computed(() => JSON.stringify([props.companyId, props.build.work_order, props.build.status]));
const selectedEvidence = computed(() => JSON.stringify([scope.value, selected.value, part.value?.quantity,
  [...(part.value?.serials ?? [])].sort()]));
const canQuarantine = computed(() => !props.busy && !!part.value && !!reason.value.trim() &&
  (props.build.status === "picked" || (props.build.status === "return_pending" && props.build.can_cancel)) &&
  (!part.value.serials.length || part.value.serials.includes(serial.value)));
watch(scope, () => {
  scans.value = "";
  selected.value = "";
  cancelling.value = false;
}, { flush: "sync" });
watch(selectedEvidence, () => {
  serial.value = "";
  reason.value = "";
}, { flush: "sync" });
const pick = () => {
  if (props.busy || props.build.status !== "released" || !matches.value) return;
  return props.run(() => api.pickBuild({
    ...request(), serial_numbers: scanned.value, operation_reference: crypto.randomUUID(),
  }));
};
const quarantine = () => {
  if (!canQuarantine.value) return;
  return props.run(() => api.failBuildComponent({
    ...request(), item_code: selected.value, serial: serial.value, reason: reason.value.trim(),
    operation_reference: crypto.randomUUID(),
  }));
};
const replace = () => {
  const failure = failed.value;
  if (props.busy || props.build.status !== "paused" || !failure || (failure.serial && !serial.value.trim())) return;
  return props.run(() => api.replaceBuildComponent({
    ...request(), item_code: failure.item_code, serial: serial.value.trim(),
    operation_reference: crypto.randomUUID(),
  }));
};
const returnParts = () => {
  if (props.busy || !props.build.can_cancel || props.build.status !== "return_pending" || !inspected.value) return;
  const revision = props.build.return_revision;
  return props.run(() => api.confirmBuildReturn({
    ...request(), inspected: true, ...(revision ? { return_revision: revision } : {}),
  }));
};
const input = "block rounded border border-slate-500 px-2 min-h-11 max-w-full dark:bg-slate-800";
const button = "rounded border border-slate-500 px-3 min-h-11 font-medium disabled:opacity-50";
</script>

<template>
  <section class="mt-3 space-y-2 border-t pt-2" :aria-label="t('trackingWorkOrder')">
    <p>{{ t("trackingWorkOrder") }} · <bdi dir="ltr">{{ build.work_order }}</bdi></p>
    <p v-if="build.finished_serials?.length" class="break-words">
      {{ t("trackingSerialNumber") }} · <bdi dir="ltr">{{ build.finished_serials.join(", ") }}</bdi>
      <template v-if="build.finished_sku">
        <LabelButton v-for="unit in build.finished_serials" :key="unit" :title="build.finished_sku" :value="unit" show-value />
      </template>
    </p>
    <ul v-if="build.components.length" class="flex flex-wrap gap-x-4 gap-y-1">
      <li v-for="part in build.components" :key="part.item_code" class="break-words">
        <bdi dir="ltr"><template v-if="part.serials.length">{{ part.serials.join(", ") }} · </template>{{ sku(part.item_code) }} × {{ part.quantity }}</bdi>
        <LabelButton v-for="unit in part.serials" :key="unit" :title="sku(part.item_code)" :value="unit" show-value />
      </li>
    </ul>
    <p v-for="(failure, index) in build.failures" :key="index" class="break-words">
      {{ t("buildQuarantined") }} · <bdi dir="ltr">{{ sku(failure.item_code) }} {{ failure.serial }}</bdi>
      · <bdi>{{ failure.reason }}</bdi>
      <LabelButton v-if="failure.serial" :title="sku(failure.item_code)" :value="failure.serial" />
      <template v-if="failure.replacement_serial"> · {{ t("buildReplacement") }} <bdi dir="ltr">{{ failure.replacement_serial }}</bdi></template>
    </p>
    <p v-for="p in build.required_parts" :key="p.sku" dir="ltr">
      {{ p.sku }} × {{ p.quantity }} · {{ p.serials.filter(s => scanned.includes(s)).length }}/{{ p.serials.length }} {{ p.serials.join(", ") }}
    </p>
    <form v-if="build.status === 'released'" class="space-y-2" @submit.prevent="pick">
      <label v-if="build.reserved_serials?.length" class="block">
        {{ t("pickScanSerials") }} · <bdi dir="ltr">{{ build.reserved_serials.join(", ") }}</bdi>
        <textarea v-model="scans" dir="ltr" :class="input" rows="2" required :aria-invalid="!!scans && !matches" data-test="build-scans"></textarea>
      </label>
      <button :class="button" :disabled="busy || !matches" data-test="build-pick">{{ t("buildPick") }}</button>
    </form>
    <details v-if="build.components.length && (build.status === 'picked' || (build.can_cancel && build.status === 'return_pending'))">
      <summary class="cursor-pointer py-2 font-medium" data-test="build-fault">{{ t("buildFault") }}</summary>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="quarantine">
        <label>{{ t("buildPart") }}
          <select v-model="selected" required :class="input" data-test="build-part" dir="ltr">
            <option disabled value="">—</option>
            <option v-for="c in build.components" :key="sku(c.item_code)" :value="c.item_code">{{ sku(c.item_code) }} × {{ c.quantity }}</option>
          </select>
        </label>
        <label v-if="part?.serials.length">{{ t("trackingSerialNumber") }}
          <select v-model="serial" required :class="input" data-test="build-serial" dir="ltr">
            <option disabled value="">—</option>
            <option v-for="s in part.serials" :key="s">{{ s }}</option>
          </select>
        </label>
        <label>{{ t("buildReason") }}
          <input v-model="reason" :class="input" data-test="build-reason" required maxlength="140" dir="auto" />
        </label>
        <button :class="button" :disabled="!canQuarantine" data-test="build-quarantine">{{ t("buildQuarantine") }}</button>
      </form>
    </details>
    <template v-if="build.status === 'paused' && failed">
      <p role="status" class="font-semibold" data-test="build-paused">{{ t("buildPaused") }} · <bdi dir="ltr">{{ sku(failed.item_code) }} × 1</bdi></p>
      <p v-if="build.replacement">{{ t("buildReplacement") }} · <bdi>{{ build.replacement.shelf }} · {{ build.replacement.serial }}</bdi></p>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="replace">
        <label v-if="failed.serial">{{ t("buildReplacement") }}
          <input v-model="serial" required :class="input" dir="ltr" data-test="build-replacement" />
        </label>
        <button :class="button" :disabled="busy || (!!failed.serial && !serial.trim())" data-test="build-resume">{{ t("buildResume") }}</button>
      </form>
    </template>
    <div v-if="build.can_cancel && build.status === 'return_pending'" class="flex flex-wrap items-center gap-3">
      <label><input v-model="inspected" type="checkbox" data-test="build-inspect" /> {{ t("buildInspected") }}</label>
      <button type="button" :class="button" :disabled="busy || !inspected" data-test="build-return"
        @click="returnParts">{{ t("buildReturn") }}</button>
    </div>
    <div v-else-if="build.can_cancel && ['released', 'picked', 'paused'].includes(build.status)" class="flex flex-wrap items-center gap-2">
      <button v-if="!cancelling" type="button" :class="button" :disabled="busy" data-test="build-cancel" @click="cancelling = true">{{ t("buildCancel") }}</button>
      <template v-else>
        <button type="button" :class="button" :disabled="busy" data-test="build-cancel-confirm" @click="run(() => api.cancelBuild(request()))">{{ t("buildCancelConfirm") }}</button>
        <button type="button" :class="button" :disabled="busy" @click="cancelling = false">{{ t("cancel") }}</button>
      </template>
    </div>
  </section>
</template>
