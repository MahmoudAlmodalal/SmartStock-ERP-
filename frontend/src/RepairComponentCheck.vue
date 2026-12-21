<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, ApiError, type Product, type Repair, type RepairComponentCheckRequest } from "./api";
import { t } from "./i18n";

const props = defineProps<{
  companyId: string; userLogin?: string; repair: Repair | null; products: Product[];
  enabled: boolean; disabled: boolean; input: string; button: string; card: string;
}>();
const emit = defineEmits<{ pending: [repairId: string] }>();
const key = "smartstock:pending-component-check:" + JSON.stringify([props.companyId, props.userLogin ?? ""]);
const pending = ref<RepairComponentCheckRequest | null>(null);
const settled = ref(false);
const storageFailed = ref(false);
const confirmed = ref("");
const apiError = ref("");
const busy = ref(false);
const verifying = ref(false);
const host = ref<SkuSelection | null>(null);
const verifiedHost = ref("");
const hostRejected = ref(false);
const part = ref<SkuSelection | null>(null);
const slot = ref("");
const serial = ref("");
const evidence = ref("");
const checked = ref(false);
const observed = ref<(RepairComponentCheckRequest["components"][number] & { sku: string })[]>([]);
const active = computed(() => props.enabled && props.repair?.status === "in_repair");
const idPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const serialPattern = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
const evidencePattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/;
const slotPattern = /^[A-Z0-9][A-Z0-9_-]{0,31}$/;
const serialTracked = (selection: SkuSelection | null) => selection?.tracking === "serial" || selection?.tracking === "serial_batch";
const verified = computed(() => !!verifiedHost.value && verifiedHost.value === host.value?.product_id);
let verifyRevision = 0;

function resetRows() {
  observed.value = [];
  part.value = null;
  slot.value = serial.value = evidence.value = "";
  checked.value = false;
}
watch([() => props.repair?.repair_id, () => props.repair?.serial_number, () => host.value?.product_id], () => {
  ++verifyRevision;
  verifying.value = false;
  verifiedHost.value = "";
  hostRejected.value = false;
  apiError.value = "";
  resetRows();
}, { flush: "sync" });
watch(pending, attempt => emit("pending", attempt?.repair_id ?? ""), { flush: "sync" });

async function verifyHost() {
  const repair = props.repair;
  const product = host.value?.product_id;
  if (!active.value || !repair || !product || !serialTracked(host.value) || pending.value || props.disabled || busy.value || verifying.value) return;
  const revision = ++verifyRevision;
  verifying.value = true;
  apiError.value = "";
  hostRejected.value = false;
  try {
    const response = await api.traceInventory(props.companyId, product, "serial", repair.serial_number, 1);
    if (revision !== verifyRevision) return;
    if (response?.identifier === repair.serial_number && response.product_id === product &&
      response.kind === "serial" && response.page === 1 && response.original_assembly) {
      verifiedHost.value = product;
    } else {
      hostRejected.value = true;
    }
  } catch (failure) {
    if (revision === verifyRevision) apiError.value = failure instanceof ApiError ? failure.code : "unknown";
  } finally {
    if (revision === verifyRevision) verifying.value = false;
  }
}

const canAdd = computed(() => verified.value && serialTracked(part.value) && part.value?.product_id !== verifiedHost.value
  && observed.value.length < 24 && slotPattern.test(slot.value.toUpperCase()) && serialPattern.test(serial.value)
  && serial.value.toLowerCase() !== props.repair?.serial_number.toLowerCase()
  && !observed.value.some(row => row.slot === slot.value.toUpperCase() || row.part_serial.toLowerCase() === serial.value.toLowerCase()));
function addSlot() {
  if (!canAdd.value || !part.value || props.disabled || busy.value || pending.value) return;
  observed.value.push({ slot: slot.value.toUpperCase(), product_id: part.value.product_id, part_serial: serial.value, sku: part.value.sku });
  part.value = null;
  slot.value = serial.value = "";
  checked.value = false;
}
function removeSlot(index: number) {
  observed.value.splice(index, 1);
  checked.value = false;
}
function readPending(): RepairComponentCheckRequest | null {
  const saved = JSON.parse(sessionStorage.getItem(key) ?? "null");
  if (!saved) return null;
  if (saved.company_id !== props.companyId || saved.physical_check_confirmed !== true ||
      ![saved.repair_id, saved.host_product_id, saved.operation_reference].every(id => typeof id === "string" && idPattern.test(id)) ||
      typeof saved.device_serial !== "string" || !serialPattern.test(saved.device_serial) ||
      typeof saved.evidence_reference !== "string" || !evidencePattern.test(saved.evidence_reference) ||
      !Array.isArray(saved.components) || saved.components.length < 1 || saved.components.length > 24 ||
      !saved.components.every((row: UnknownSlot) => row && typeof row === "object" &&
        typeof row.slot === "string" && slotPattern.test(row.slot) &&
        typeof row.product_id === "string" && idPattern.test(row.product_id) &&
        typeof row.part_serial === "string" && serialPattern.test(row.part_serial))) throw new Error("Invalid component checkpoint.");
  return { company_id: saved.company_id, repair_id: saved.repair_id, host_product_id: saved.host_product_id,
    device_serial: saved.device_serial, operation_reference: saved.operation_reference,
    evidence_reference: saved.evidence_reference, physical_check_confirmed: true,
    components: saved.components.map(({ slot, product_id, part_serial }: RepairComponentCheckRequest["components"][number]) =>
      ({ slot, product_id, part_serial })) };
}
type UnknownSlot = Partial<Record<"slot" | "product_id" | "part_serial", unknown>> | null;
function clear(attempt: RepairComponentCheckRequest) {
  try {
    const saved = readPending();
    if (saved?.operation_reference === attempt.operation_reference) sessionStorage.removeItem(key);
    pending.value = saved && saved.operation_reference !== attempt.operation_reference ? saved : null;
    settled.value = false;
    storageFailed.value = false;
  } catch { storageFailed.value = true; }
}
async function post(attempt: RepairComponentCheckRequest) {
  if (busy.value || props.disabled) return;
  busy.value = true;
  apiError.value = "";
  try {
    const result = await api.recordRepairComponentCheck(attempt);
    if (typeof result?.component_check_id !== "string" || !idPattern.test(result.component_check_id)
      || result.repair_id !== attempt.repair_id || result.operation_reference !== attempt.operation_reference) {
      throw new ApiError("server", 502, "Missing or mismatched component check confirmation.");
    }
    confirmed.value = result.component_check_id;
    resetRows();
    settled.value = true;
    clear(attempt);
  } catch (failure) {
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["authentication_required", "permission_denied"].includes(failure.code)) {
      settled.value = true;
      clear(attempt);
    }
    apiError.value = failure instanceof ApiError ? failure.code : "unknown";
  } finally { busy.value = false; }
}
const canSave = computed(() => active.value && verified.value && !part.value && !slot.value && !serial.value
  && checked.value && evidencePattern.test(evidence.value) && observed.value.length > 0
  && !props.disabled && !busy.value && !pending.value);
function submit() {
  if (!canSave.value || !props.repair) return;
  const attempt: RepairComponentCheckRequest = {
    company_id: props.companyId, repair_id: props.repair.repair_id, host_product_id: verifiedHost.value,
    device_serial: props.repair.serial_number, operation_reference: crypto.randomUUID(), evidence_reference: evidence.value,
    physical_check_confirmed: true, components: observed.value.map(({ slot, product_id, part_serial }) => ({ slot, product_id, part_serial })),
  };
  try {
    const saved = readPending();
    if (saved) { pending.value = saved; return; }
    sessionStorage.setItem(key, JSON.stringify(attempt));
  } catch { storageFailed.value = true; return; }
  storageFailed.value = false;
  confirmed.value = "";
  pending.value = attempt;
  void post(attempt);
}
function retry() {
  if (!pending.value || busy.value || props.disabled) return;
  if (settled.value) clear(pending.value);
  else void post(pending.value);
}

onMounted(() => {
  try { pending.value = readPending(); }
  catch { storageFailed.value = true; }
});
</script>

<template>
  <section v-if="active || pending || confirmed || storageFailed" :class="[card, 'space-y-3']" data-test="repair-component-check">
    <h3 class="font-semibold">{{ t("repairComponentCheckTitle") }}</h3>
    <p v-if="apiError" role="alert">{{ t("errors." + apiError) }}</p>
    <p v-if="storageFailed" role="alert">{{ t(settled ? "repairActivityCleanupError" : "repairComponentCheckStorage") }}</p>
    <p v-if="confirmed" role="status" data-test="repair-component-check-confirmed">
      {{ t("repairComponentCheckSaved") }} <bdi>{{ confirmed }}</bdi>
    </p>
    <div v-if="pending" class="space-y-2" data-test="repair-component-check-pending">
      <p v-if="!settled" role="status">{{ t("repairComponentCheckPending") }} <bdi>{{ pending.device_serial }}</bdi></p>
      <button type="button" :class="button" :disabled="busy || disabled" @click="retry" data-test="repair-component-check-retry">
        {{ t(settled ? "quoteRetryCleanup" : "repairComponentCheckRetry") }}
      </button>
    </div>
    <form v-if="active && repair" @submit.prevent="submit">
      <fieldset :disabled="busy || disabled || !!pending" class="space-y-2">
        <p>{{ t("trackingComponentCheckLimit") }}</p>
        <p>{{ t("trackingSerialNumber") }}: <bdi>{{ repair.serial_number }}</bdi></p>
        <p>{{ t("repairComponentHostSku") }}</p>
        <ActiveSkuPicker :key="repair.repair_id + ':host'" v-model="host" :company-id="companyId" :products="products"
          search-test="repair-component-host" select-test="repair-component-host-product" :input-class="input" :button-class="button" tracked />
        <button type="button" :class="button" :disabled="verifying || verified || !serialTracked(host)" @click="verifyHost"
          data-test="repair-component-verify">{{ t("repairComponentVerifyDevice") }}</button>
        <p v-if="hostRejected" role="alert" data-test="repair-component-host-rejected">{{ t("repairComponentHostRejected") }}</p>
        <template v-if="verified">
          <p role="status">{{ t("repairComponentHostVerified") }}</p>
          <div class="space-y-2">
            <label>{{ t("repairComponentSlot") }}<input v-model.trim="slot" :class="input" maxlength="32" dir="ltr"
              autocomplete="off" data-test="repair-component-slot"></label>
            <p>{{ t("repairComponentPartSku") }}</p>
            <ActiveSkuPicker :key="repair.repair_id + ':part'" v-model="part" :company-id="companyId" :products="products"
              :excluded-ids="[verifiedHost]" search-test="repair-component-part" select-test="repair-component-part-product"
              :input-class="input" :button-class="button" tracked />
            <label>{{ t("repairScannedPart") }}<input v-model.trim="serial" :class="input" maxlength="80" dir="ltr"
              autocomplete="off" data-test="repair-component-serial"></label>
            <button type="button" :class="button" :disabled="!canAdd" @click="addSlot" data-test="repair-component-add">
              {{ t("repairComponentAddSlot") }}
            </button>
          </div>
          <ul v-if="observed.length" class="space-y-1" data-test="repair-component-list">
            <li v-for="(row, index) in observed" :key="row.slot" class="flex flex-wrap items-center gap-2">
              <bdi>{{ row.slot }}</bdi> · <bdi>{{ row.sku }}</bdi> · <bdi>{{ row.part_serial }}</bdi>
              <button type="button" :class="button" @click="removeSlot(index)">{{ t("repairComponentRemoveSlot") }}</button>
            </li>
          </ul>
          <label>{{ t("repairApprovalEvidence") }}<input v-model.trim="evidence" :class="input" maxlength="80" autocomplete="off"
            data-test="repair-component-evidence"></label>
          <label class="block"><input v-model="checked" type="checkbox" data-test="repair-component-attest"> {{ t("repairComponentAttest") }}</label>
          <button :class="button" :disabled="!canSave" data-test="repair-component-save">{{ t("save") }}</button>
        </template>
      </fieldset>
    </form>
  </section>
</template>
