<script setup lang="ts">
import WhatsAppShare from "./WhatsAppShare.vue";
import { repairSummary } from "./whatsapp";
import { useDraft } from "./useDraft";
import { wholeUnitQuantity } from "./unit-quantity";
import { positiveRepairCharge, repairHourlyRate } from "./repair-hourly-rate";
import { repairApprovalAmount } from "./repair-approval-amount";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import RepairComponentCheck from "./RepairComponentCheck.vue";
import SerialLookup from "./SerialLookup.vue";
import RepairReplacementPreview from "./RepairReplacementPreview.vue";
import { api, ApiError, type BillingDetails, type Product, type Repair, type RepairApprovalRequest, type RepairDetail, type RepairInstallationRequest, type RepairReplacementRequest, type SalesCustomer } from "./api";
import { displayDate, locale, t } from "./i18n";

const props = defineProps<{ companyId: string; initial?:string; userLogin?: string; billingRequired?: boolean; printingAllowed?: boolean }>();
const input = "field";
const button = "action";
const recordSearch = ref(props.initial ?? "");
const appliedRecordSearch = ref(recordSearch.value.trim());
const card = "panel";
const company = { company_id: props.companyId };
const rows = ref<Awaited<ReturnType<typeof api.repairs>> | null>(null);
const canPostRepair = computed(() => rows.value?.diagnosis_only === false);
const serialSearch = ref("");
const appliedSerial = ref("");
const detail = ref<RepairDetail | null>(null);
const printing = ref(false);
let printRevision = 0;
function invalidatePrint() { ++printRevision; printing.value = false; }
watch([() => props.companyId, () => props.userLogin, () => props.printingAllowed, () => detail.value?.repair_id, locale],
  invalidatePrint, { flush: "sync" });
onMounted(() => window.addEventListener("pagehide", invalidatePrint));
onBeforeUnmount(() => {
  window.removeEventListener("pagehide", invalidatePrint);
  invalidatePrint();
});
const customers = ref<SalesCustomer[]>([]);
const products = ref<Product[]>([]);
const shelves = ref<Awaited<ReturnType<typeof api.returnLocations>>["locations"]>([]);
const error = ref<ApiError | null>(null);
const busy = ref(false);
watch(busy, (active) => { if (active) invalidatePrint(); }, { flush: "sync" });
const confirmedIntake = ref<{ repairId: string; serial: string; code?: string } | null>(null);
const intake = ref({ customer_id: "", device: "", serial_number: "", intake_condition: "" });
const part = ref({ location_id: "", quantity: "1" });
const selectedPart = ref<SkuSelection | null>(null);
const partSerial = ref("");
const partSerialPattern = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
const serialPart = computed(() => selectedPart.value?.tracking === "serial");
const unsupportedSerialPart = computed(() => selectedPart.value?.tracking === "serial_batch");
watch(() => selectedPart.value?.product_id, () => {
  partSerial.value = "";
  if (serialPart.value) part.value.quantity = "1";
}, { flush: "sync" });
watch(() => part.value.location_id, () => { partSerial.value = ""; }, { flush: "sync" });
const currentApproval = computed(() => detail.value?.current_approval ?? null);
function approvedRemaining(productId: string, approvedQuantity: number) {
  const used = detail.value?.activities.reduce((total, activity) =>
    total + (activity.kind === "parts" && activity.product_id === productId ? activity.quantity : 0), 0) ?? 0;
  return Math.max(0, approvedQuantity - used);
}
const selectedPartRemaining = computed(() => {
  if (!detail.value?.requires_approval) return 10000;
  const approved = currentApproval.value?.parts.find(line => line.product_id === selectedPart.value?.product_id);
  return approved ? approvedRemaining(approved.product_id, approved.quantity) : 0;
});
const approvalUnconfirmed = computed(() => !!pendingApproval.value && pendingApproval.value.repair_id === detail.value?.repair_id);
const issueQuantity = computed(() => wholeUnitQuantity(part.value.quantity));
const validIssueQuantity = computed(() => issueQuantity.value !== null && issueQuantity.value >= 1
  && issueQuantity.value <= selectedPartRemaining.value);
const canIssuePart = computed(() => canPostRepair.value && !approvalUnconfirmed.value
  && !unsupportedSerialPart.value && validIssueQuantity.value
  && (!serialPart.value || (detail.value?.requires_approval && !!currentApproval.value
    && issueQuantity.value === 1 && partSerialPattern.test(partSerial.value))));
const canIssueInvoice = computed(() => canPostRepair.value && !approvalUnconfirmed.value
  && (!detail.value?.requires_approval || Number(currentApproval.value?.max_gross) > 0));
const { status: intakeDraft, canRetryRead: canRetryIntakeDraft, retryRead: retryIntakeDraft }=useDraft(props.companyId,"repair",{intake});
const labor = ref({ minutes: "30", hourly_cost: "" });
const laborRate = computed(() => repairHourlyRate(labor.value.hourly_cost));
const laborMinutes = computed(() => {
  const minutes = wholeUnitQuantity(labor.value.minutes);
  return minutes !== null && minutes >= 1 && minutes <= 10080 ? minutes : null;
});
const diagnosis = ref("");
const fee = ref("");
const serviceFee = computed(() => positiveRepairCharge(fee.value));
const billing = ref<BillingDetails>({ name: "", country: "", buyer_type: "b2c" });
// The tab keeps only the opaque reference, not customer, device, or condition details.
const intakeKey = `smartstock:pending-repair-intake:${props.companyId}:${props.userLogin ?? ""}`;
const pendingIntake = ref("");
const intakeNotFound = ref(false);
const intakeStorageIssue = ref<"blocked" | "cleanup" | null>(null);
const intakeLocked = computed(() => busy.value || !!historyNeedsRefresh.value
  || intakeStorageIssue.value === "cleanup" || (!!pendingIntake.value && !intakeNotFound.value));
type PartRequest = Parameters<typeof api.issueRepairPart>[0];
type PartAttempt = { request: PartRequest; sku: string };
type LaborRequest = Parameters<typeof api.recordRepairLabor>[0];
type LaborAttempt = { kind: "labor"; request: LaborRequest };
type ActivityAttempt = PartAttempt | LaborAttempt;
function isLabor(attempt: ActivityAttempt): attempt is LaborAttempt {
  return "kind" in attempt && attempt.kind === "labor";
}
// Keep the existing per-tab slot so a pending part from an earlier build can still be recovered.
const pendingKey = `smartstock:pending-repair-part:${props.companyId}:${props.userLogin ?? ""}`;
const pendingActivity = ref<ActivityAttempt | null>(null);
const pendingPart = computed(() => pendingActivity.value && !isLabor(pendingActivity.value) ? pendingActivity.value : null);
const pendingLabor = computed(() => pendingActivity.value && isLabor(pendingActivity.value) ? pendingActivity.value : null);
const emptyApproval = () => ({ approved_at: "", channel: "" as RepairApprovalRequest["channel"] | "",
  evidence_reference: "", max_gross: "", confirmed: false });
const approvalDraft = ref(emptyApproval());
const approvedAmount = computed(() => repairApprovalAmount(approvalDraft.value.max_gross));
const approvalSku = ref<SkuSelection | null>(null);
const approvalQty = ref("1");
const approvalQuantity = computed(() => wholeUnitQuantity(approvalQty.value));
const validApprovalQuantity = computed(() => approvalQuantity.value !== null && approvalQuantity.value >= 1
  && approvalQuantity.value <= 10000);
const approvalParts = ref<{ product_id: string; sku: string; quantity: number }[]>([]);
const pendingApproval = ref<RepairApprovalRequest | null>(null);
const savedApproval = ref("");
const validApprovalPart = computed(() => approvalSku.value && validApprovalQuantity.value
  && approvalParts.value.length < 50
  && !approvalParts.value.some(part => part.product_id === approvalSku.value?.product_id));
const validApproval = computed(() => {
  const draft = approvalDraft.value;
  return !!draft.channel && draft.confirmed && !approvalSku.value
    && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$/.test(draft.approved_at)
    && /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/.test(draft.evidence_reference)
    && approvedAmount.value !== null
    && (Number(approvedAmount.value) > 0 || approvalParts.value.length > 0);
});
const confirmedPart = ref<{ repairId: string; stockEntry: string; sku: string; quantity: number; serial?: string } | null>(null);
const confirmedLabor = ref<{ minutes: number; activityId: string } | null>(null);
const activitySettled = ref(false);
const activityStorageIssue = ref<"blocked" | "cleanup" | null>(null);
const historyNeedsRefresh = ref("");
const pendingComponentCheckRepair = ref("");
const installationKey = `smartstock:pending-repair-installation:${props.companyId}:${props.userLogin ?? ""}`;
const pendingInstallation = ref<RepairInstallationRequest | null>(null);
const installationSettled = ref(false);
const installationStorageError = ref(false);
const installationConfirmed = ref("");
const installationDraft = ref({ issue: "", serial: "", evidence: "", checked: false });
const evidencePattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$/;
function readPendingInstallation(): RepairInstallationRequest | null {
  const value = JSON.parse(sessionStorage.getItem(installationKey) ?? "null");
  if (!value) return null;
  if (value.company_id !== props.companyId || value.physical_check_confirmed !== true ||
      ![value.repair_id, value.issue_activity_id, value.operation_reference].every(
        id => typeof id === "string" && /^[0-9a-f-]{36}$/i.test(id)) ||
      typeof value.part_serial !== "string" || !partSerialPattern.test(value.part_serial) ||
      typeof value.evidence_reference !== "string" || !evidencePattern.test(value.evidence_reference)) {
    throw new Error("Invalid repair installation recovery.");
  }
  const { company_id, repair_id, issue_activity_id, operation_reference, part_serial, evidence_reference } = value;
  return { company_id, repair_id, issue_activity_id, operation_reference, part_serial, evidence_reference, physical_check_confirmed: true };
}
function clearPendingInstallation(attempt: RepairInstallationRequest) {
  try {
    const saved = readPendingInstallation();
    if (saved?.operation_reference === attempt.operation_reference) sessionStorage.removeItem(installationKey);
    pendingInstallation.value = saved && saved.operation_reference !== attempt.operation_reference ? saved : null;
    installationSettled.value = false;
    installationStorageError.value = false;
  } catch { installationStorageError.value = true; }
}
const hasInstallation = (activityId: string) =>
  !!detail.value?.installations?.some(record => record.issue_activity_id === activityId);
const canRecordInstallation = (entry: RepairDetail["activities"][number]) =>
  canPostRepair.value && detail.value?.status === "in_repair" && entry.kind === "parts"
    && !!entry.part_serial && entry.quantity === 1 && entry.stock_issue_state === "posted"
    && !hasInstallation(entry.activity_id);
const installationIssue = computed(() => detail.value?.activities.find(entry =>
  entry.kind === "parts" && entry.activity_id === installationDraft.value.issue));
const validInstallation = computed(() => {
  const entry = installationIssue.value;
  const draft = installationDraft.value;
  return entry?.kind === "parts" && canRecordInstallation(entry) && draft.checked
    && draft.serial === entry.part_serial && evidencePattern.test(draft.evidence);
});
function openInstallation(issue: string) {
  installationDraft.value = { issue, serial: "", evidence: "", checked: false };
}
const sendInstallation = (attempt: RepairInstallationRequest) => run(async () => {
  try {
    const result = await api.recordRepairInstallation(attempt);
    if (!result?.installation_id) throw new ApiError("server", 502, "Missing installation confirmation.");
    installationConfirmed.value = result.installation_id;
    installationDraft.value = { issue: "", serial: "", evidence: "", checked: false };
  } catch (failure) {
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["authentication_required", "permission_denied"].includes(failure.code)) {
      installationSettled.value = true;
      clearPendingInstallation(attempt);
    }
    throw failure;
  }
  installationSettled.value = true;
  clearPendingInstallation(attempt);
  await refreshActivityHistory(attempt.repair_id);
});
function recordInstallation() {
  const repair = detail.value;
  if (!repair || !validInstallation.value || busy.value || pendingInstallation.value ||
      pendingActivity.value || historyNeedsRefresh.value) return;
  const draft = installationDraft.value;
  const attempt: RepairInstallationRequest = {
    ...company, repair_id: repair.repair_id, issue_activity_id: draft.issue, operation_reference: crypto.randomUUID(),
    part_serial: draft.serial, evidence_reference: draft.evidence, physical_check_confirmed: true,
  };
  try {
    const saved = readPendingInstallation();
    if (saved) { pendingInstallation.value = saved; return; }
    sessionStorage.setItem(installationKey, JSON.stringify(attempt));
  } catch { installationStorageError.value = true; return; }
  installationStorageError.value = false;
  installationConfirmed.value = "";
  pendingInstallation.value = attempt;
  return sendInstallation(attempt);
}
function retryInstallation() {
  if (busy.value || !pendingInstallation.value) return;
  if (installationSettled.value) return clearPendingInstallation(pendingInstallation.value);
  return sendInstallation(pendingInstallation.value);
}

const replacementKey = "smartstock:pending-repair-replacement:" + JSON.stringify([props.companyId, props.userLogin ?? ""]);
const pendingReplacement = ref<RepairReplacementRequest | null>(null);
const replacementSettled = ref(false);
const replacementStorageError = ref(false);
const replacementConfirmed = ref("");
const replacementIdPattern = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const replacementSlotPattern = /^[A-Z0-9][A-Z0-9_-]{0,31}$/;
function readPendingReplacement(): RepairReplacementRequest | null {
  const value = JSON.parse(sessionStorage.getItem(replacementKey) ?? "null");
  if (!value) return null;
  if (value.company_id !== props.companyId || value.physical_replacement_confirmed !== true
    || ![value.repair_id, value.installation_id, value.before_check_id, value.after_check_id, value.operation_reference]
      .every(id => typeof id === "string" && replacementIdPattern.test(id))
    || value.before_check_id === value.after_check_id || typeof value.slot !== "string" || !replacementSlotPattern.test(value.slot)
    || typeof value.removed_serial !== "string" || !partSerialPattern.test(value.removed_serial)
    || typeof value.evidence_reference !== "string" || !evidencePattern.test(value.evidence_reference)) {
    throw new Error("Invalid replacement recovery.");
  }
  const { company_id, repair_id, installation_id, before_check_id, after_check_id, operation_reference,
    slot, removed_serial, evidence_reference } = value;
  return { company_id, repair_id, installation_id, before_check_id, after_check_id, operation_reference,
    slot, removed_serial, evidence_reference, physical_replacement_confirmed: true };
}
function clearPendingReplacement(attempt: RepairReplacementRequest) {
  try {
    const saved = readPendingReplacement();
    if (saved?.operation_reference === attempt.operation_reference) sessionStorage.removeItem(replacementKey);
    pendingReplacement.value = saved && saved.operation_reference !== attempt.operation_reference ? saved : null;
    replacementStorageError.value = false;
    replacementSettled.value = false;
  } catch { replacementStorageError.value = true; }
}
const replacementBlocked = computed(() => busy.value || !!pendingReplacement.value || !!historyNeedsRefresh.value
  || !!pendingInstallation.value || !!pendingActivity.value || !!pendingComponentCheckRepair.value);
type ReplacementEvidence = Pick<RepairReplacementRequest, "slot" | "before_check_id" | "after_check_id" | "removed_serial" | "evidence_reference">;
function recordReplacement(installationId: string, evidence: ReplacementEvidence) {
  const repair = detail.value;
  if (replacementBlocked.value || !repair || !canPostRepair.value || repair.status !== "in_repair"
    || !repair.installations?.some(record => record.installation_id === installationId
      && record.stock_issue_state === "posted" && record.part_serial.toLowerCase() !== evidence.removed_serial.toLowerCase())
    || repair.replacements?.some(record => record.installation_id === installationId)
    || !replacementIdPattern.test(evidence.before_check_id) || !replacementIdPattern.test(evidence.after_check_id)
    || evidence.before_check_id === evidence.after_check_id || !replacementSlotPattern.test(evidence.slot)
    || !partSerialPattern.test(evidence.removed_serial) || !evidencePattern.test(evidence.evidence_reference)) return;
  const attempt: RepairReplacementRequest = { ...evidence, ...company, repair_id: repair.repair_id,
    installation_id: installationId, operation_reference: crypto.randomUUID(), physical_replacement_confirmed: true };
  try {
    const saved = readPendingReplacement();
    if (saved) { pendingReplacement.value = saved; return; }
    sessionStorage.setItem(replacementKey, JSON.stringify(attempt));
  } catch { replacementStorageError.value = true; return; }
  replacementStorageError.value = false;
  replacementConfirmed.value = "";
  pendingReplacement.value = attempt;
  return sendReplacement(attempt);
}
const sendReplacement = (attempt: RepairReplacementRequest) => run(async () => {
  try {
    const result = await api.recordRepairReplacement(attempt);
    if (typeof result?.replacement_id !== "string" || !replacementIdPattern.test(result.replacement_id)
      || result.repair_id !== attempt.repair_id || result.installation_id !== attempt.installation_id
      || result.operation_reference !== attempt.operation_reference) {
      throw new ApiError("server", 502, "Missing or mismatched replacement confirmation.");
    }
    replacementConfirmed.value = result.replacement_id;
  } catch (failure) {
    if (failure instanceof ApiError && ["validation_error", "repair_state", "idempotency_conflict"].includes(failure.code)) {
      replacementSettled.value = true;
      clearPendingReplacement(attempt);
    }
    throw failure;
  }
  replacementSettled.value = true;
  clearPendingReplacement(attempt);
  await refreshActivityHistory(attempt.repair_id);
});
function retryReplacement() {
  if (busy.value || !pendingReplacement.value) return;
  if (replacementSettled.value) return clearPendingReplacement(pendingReplacement.value);
  return sendReplacement(pendingReplacement.value);
}

const confirmedInvoices = ref<Record<string, string>>({});
const lastInvoice = ref("");
type RepairInvoiceRequest = Parameters<typeof api.issueRepairInvoice>[0];
// The request is kept only in the open view. The tab stores the opaque visit ID, never billing details or amount.
const pendingInvoice = ref<RepairInvoiceRequest | null>(null);
const invoiceVisitKey = "smartstock:pending-repair-invoice:" + JSON.stringify([props.companyId, props.userLogin]);
const pendingInvoiceVisit = ref("");
const invoiceNotFound = ref(false);
const invoiceStorageIssue = ref<"blocked" | "cleanup" | null>(null);
const visitReference = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

function readInvoiceVisit() {
  const visit = sessionStorage.getItem(invoiceVisitKey) ?? "";
  if (visit && !visitReference.test(visit)) throw new Error("Invalid repair invoice visit reference.");
  return visit;
}

function clearInvoiceVisit(visit: string) {
  try {
    const current = readInvoiceVisit();
    if (current === visit) sessionStorage.removeItem(invoiceVisitKey);
    pendingInvoiceVisit.value = current === visit ? "" : current;
    invoiceStorageIssue.value = null;
  } catch { invoiceStorageIssue.value = "cleanup"; }
}
const invoiceNumber = computed(() => detail.value
  ? (detail.value.invoice || confirmedInvoices.value[detail.value.repair_id] || "") : "");

function readPendingActivity(): ActivityAttempt | null {
  const value = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null") as ActivityAttempt | null;
  if (!value) return null;
  if (value.request?.company_id !== props.companyId || typeof value.request.operation_reference !== "string"
    || typeof value.request.repair_id !== "string") throw new Error("Invalid pending repair activity.");
  if (isLabor(value)) {
    if (!Number.isInteger(value.request.minutes) || typeof value.request.hourly_cost !== "string") {
      throw new Error("Invalid pending repair labor.");
    }
  } else if (typeof value.request.product_id !== "string" || typeof value.request.location_id !== "string"
    || !Number.isInteger(value.request.quantity) || typeof value.sku !== "string"
    || (value.request.part_serial !== undefined && (typeof value.request.part_serial !== "string" ||
      !partSerialPattern.test(value.request.part_serial) || value.request.quantity !== 1))) {
    throw new Error("Invalid pending repair part.");
  }
  return value;
}
function clearPendingActivity(attempt: ActivityAttempt) {
  try {
    const saved = readPendingActivity();
    if (saved && saved.request.operation_reference !== attempt.request.operation_reference) {
      pendingActivity.value = saved;
    } else {
      if (saved) {
        try { sessionStorage.removeItem(pendingKey); }
        catch { sessionStorage.setItem(pendingKey, "null"); }
      }
      pendingActivity.value = null;
    }
    activitySettled.value = false;
    activityStorageIssue.value = null;
  } catch { activityStorageIssue.value = "cleanup"; }
}

const nameOf = (id: string) => customers.value.find((customer) => customer.customer_id === id)?.display_name ?? "";
const skuOf = (id: string) => products.value.find((product) => product.product_id === id)?.sku ?? id;

async function run(action: () => Promise<void>) {
  error.value = null;
  busy.value = true;
  try {
    await action();
  } catch (e) {
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}

function readIntakeReference() {
  const saved = sessionStorage.getItem(intakeKey) ?? "";
  if (saved && !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(saved)) {
    throw new Error("Invalid repair intake reference.");
  }
  return saved;
}

function clearIntakeReference() {
  try {
    const saved = readIntakeReference();
    if (saved && saved !== pendingIntake.value) {
      pendingIntake.value = saved;
    } else {
      if (saved) sessionStorage.removeItem(intakeKey);
      pendingIntake.value = "";
    }
    intakeNotFound.value = false;
    intakeStorageIssue.value = null;
  } catch { intakeStorageIssue.value = "cleanup"; }
}

function loadRepairs(page: number, serial = appliedSerial.value, search = appliedRecordSearch.value) {
  return api.repairs(props.companyId, page, serial, search || undefined);
}

async function refresh(repairId?: string) {
  rows.value = await loadRepairs(rows.value?.page ?? 1);
  if (repairId) {
    const loaded = await api.repairDetail(props.companyId, repairId);
    if (detail.value?.repair_id === loaded.repair_id) detail.value = loaded;
    else selectRepair(loaded);
    if (confirmedIntake.value?.repairId === loaded.repair_id && !confirmedIntake.value.serial) {
      confirmedIntake.value.serial = loaded.serial_number;
      confirmedIntake.value.code = loaded.display_code;
    }
  }
}

onMounted(() => run(async () => {
  try { pendingInvoiceVisit.value = readInvoiceVisit(); }
  catch { invoiceStorageIssue.value = "blocked"; }
  try { pendingIntake.value = readIntakeReference(); }
  catch { intakeStorageIssue.value = "blocked"; }
  try { pendingActivity.value = readPendingActivity(); }
  catch { activityStorageIssue.value = "blocked"; }
  try { pendingInstallation.value = readPendingInstallation(); }
  catch { installationStorageError.value = true; }
  try { pendingReplacement.value = readPendingReplacement(); }
  catch { replacementStorageError.value = true; }
  const [sales, catalog, locations] = await Promise.all([api.sales(props.companyId), api.products(props.companyId), api.returnLocations(props.companyId)]);
  customers.value = sales.customers;
  products.value = catalog.products;
  shelves.value = locations.locations;
  await refresh();
  if (props.initial) {
    const match = rows.value?.repairs.find(row => row.display_code === props.initial);
    if (match) selectRepair(await api.repairDetail(props.companyId, match.repair_id));
  }
}));

async function confirmIntake(repairId: string, serial = "", code?: string) {
  confirmedIntake.value = { repairId, serial, code };
  intake.value = { customer_id: "", device: "", serial_number: "", intake_condition: "" };
  detail.value = null;
  clearIntakeReference();
  await refreshActivityHistory(repairId);
}

function checkIntake() {
  if (busy.value || !pendingIntake.value) return;
  if (intakeStorageIssue.value === "cleanup") { clearIntakeReference(); return; }
  return run(async () => {
    intakeNotFound.value = false;
    const result = await api.repairIntakeResult(props.companyId, pendingIntake.value);
    if (result?.repair_id) await confirmIntake(result.repair_id, "", result.display_code);
    else if (result?.repair_id === null) intakeNotFound.value = true;
    else throw new ApiError("server", 502, "Missing repair intake lookup result.");
  });
}

function receive() {
  if (intakeLocked.value) return;
  return run(async () => {
    const body = { ...company, ...intake.value };
    let reference: string;
    const resumed = !!pendingIntake.value;
    try {
      const saved = readIntakeReference();
      if (saved && saved !== pendingIntake.value) {
        pendingIntake.value = saved;
        intakeNotFound.value = false;
        intakeStorageIssue.value = null;
        return;
      }
      reference = saved || pendingIntake.value || crypto.randomUUID();
      sessionStorage.setItem(intakeKey, reference);
    } catch {
      intakeStorageIssue.value = "blocked";
      return;
    }
    pendingIntake.value = reference;
    intakeNotFound.value = false;
    intakeStorageIssue.value = null;
    confirmedIntake.value = null;
    let result: Repair;
    try {
      result = await api.receiveRepair({ ...body, operation_reference: reference });
      if (!result?.repair_id) throw new ApiError("server", 502, "Missing repair intake confirmation.");
    } catch (failure) {
      // Preserve the opaque intake reference when a gateway cannot confirm the result.
      if (!resumed && failure instanceof ApiError && !failure.uncertain && failure.status < 500
        && !["authentication_required", "permission_denied", "idempotency_conflict"].includes(failure.code)) {
        clearIntakeReference();
      }
      throw failure;
    }
    await confirmIntake(result.repair_id, result.serial_number, result.display_code);
  });
}

function resetApprovalDraft() {
  approvalDraft.value = emptyApproval();
  approvalParts.value = [];
  approvalSku.value = null;
  approvalQty.value = "1";
}

function stageApprovalPart() {
  const quantity = approvalQuantity.value;
  if (busy.value || pendingApproval.value || !approvalSku.value || !validApprovalPart.value || quantity === null) return;
  approvalParts.value.push({ ...approvalSku.value, quantity });
  approvalSku.value = null;
  approvalQty.value = "1";
}

function sendApproval(attempt: RepairApprovalRequest) {
  return run(async () => {
    try {
      const result = await api.recordRepairApproval(attempt);
      if (!result?.approval_id) throw new ApiError("server", 502, "Missing repair approval confirmation.");
      savedApproval.value = result.approval_id;
    } catch (failure) {
      if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
        && !["authentication_required", "permission_denied"].includes(failure.code)) pendingApproval.value = null;
      throw failure;
    }
    pendingApproval.value = null;
    resetApprovalDraft();
    await refreshActivityHistory(attempt.repair_id);
  });
}

function retryApproval() {
  if (!busy.value && pendingApproval.value) return sendApproval(pendingApproval.value);
}

function recordApproval() {
  const repair = detail.value;
  const { approved_at, channel, evidence_reference } = approvalDraft.value;
  const max_gross = approvedAmount.value;
  if (max_gross === null || !repair?.requires_approval || repair.status === "returned" || repair.invoice || !channel || busy.value
    || historyNeedsRefresh.value || pendingApproval.value || !validApproval.value) return;
  const attempt = { ...company, repair_id: repair.repair_id, currency: repair.currency,
    operation_reference: crypto.randomUUID(), channel, approved_at, evidence_reference, max_gross,
    parts: approvalParts.value.map(({ product_id, quantity }) => ({ product_id, quantity })),
  };
  savedApproval.value = "";
  pendingApproval.value = attempt;
  return sendApproval(attempt);
}

function selectRepair(repair: RepairDetail) {
  if (detail.value?.repair_id !== repair.repair_id) {
    resetApprovalDraft();
    installationDraft.value = { issue: "", serial: "", evidence: "", checked: false };
  }
  detail.value = repair;
  diagnosis.value = repair.diagnosis ?? "";
  selectedPart.value = null;
  part.value = { location_id: "", quantity: "1" };
  labor.value = { minutes: "30", hourly_cost: "" };
  fee.value = "";
  const customer = customers.value.find((record) => record.customer_id === repair.customer_id);
  billing.value = { name: customer?.display_name ?? "", country: customer?.destination_country ?? "", buyer_type: "b2c" };
}
const openRepair = (repair: Repair) => run(async () => {
  selectRepair(await api.repairDetail(props.companyId, repair.repair_id));
});
const advance = (status: Repair["status"]) => run(async () => {
  if (!detail.value || historyNeedsRefresh.value === detail.value.repair_id ||
    pendingActivity.value?.request.repair_id === detail.value.repair_id || pendingInstallation.value?.repair_id === detail.value.repair_id
    || pendingComponentCheckRepair.value === detail.value.repair_id
    || pendingReplacement.value?.repair_id === detail.value.repair_id) return;
  const repair_id = detail.value.repair_id;
  await api.updateRepair({ ...company, repair_id, status, diagnosis: status === "ready" ? diagnosis.value.trim() : undefined });
  await refresh(repair_id);
});
async function refreshActivityHistory(repairId: string) {
  historyNeedsRefresh.value = repairId;
  try {
    await refresh(repairId);
    historyNeedsRefresh.value = "";
  } catch {
    // A confirmed write stays confirmed even when these reads fail.
  }
}

const sendActivity = (attempt: ActivityAttempt) => run(async () => {
  try {
    if (isLabor(attempt)) {
      const posted = await api.recordRepairLabor(attempt.request);
      if (!posted?.activity_id) throw new ApiError("server", 502, "Missing labor confirmation.");
      confirmedLabor.value = { minutes: attempt.request.minutes, activityId: posted.activity_id };
      labor.value = { minutes: "30", hourly_cost: "" };
    } else {
      const posted = await api.issueRepairPart(attempt.request);
      if (!posted?.stock_entry || !posted.activity_id ||
          (attempt.request.part_serial && posted.part_serial !== attempt.request.part_serial)) {
        throw new ApiError("server", 502, "Missing exact part issue confirmation.");
      }
      confirmedPart.value = { repairId: attempt.request.repair_id, stockEntry: posted.stock_entry,
        sku: attempt.sku, quantity: attempt.request.quantity, serial: posted.part_serial };
      selectedPart.value = null;
      part.value = { location_id: "", quantity: "1" };
    }
  } catch (failure) {
    // A structured gateway error may hide an activity already recorded for this repair.
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["authentication_required", "permission_denied", "idempotency_conflict"].includes(failure.code)) {
      if (isLabor(attempt)) labor.value = { minutes: String(attempt.request.minutes), hourly_cost: attempt.request.hourly_cost };
      activitySettled.value = true;
      clearPendingActivity(attempt);
    }
    throw failure;
  }
  activitySettled.value = true;
  clearPendingActivity(attempt);
  await refreshActivityHistory(attempt.request.repair_id);
});

function startActivity(attempt: ActivityAttempt) {
  activityStorageIssue.value = null;
  try {
    const saved = readPendingActivity();
    if (saved) { pendingActivity.value = saved; return; }
    sessionStorage.setItem(pendingKey, JSON.stringify(attempt));
  } catch {
    activityStorageIssue.value = "blocked";
    return;
  }
  if (isLabor(attempt)) confirmedLabor.value = null;
  else confirmedPart.value = null;
  pendingActivity.value = attempt;
  return sendActivity(attempt);
}

function addPart() {
  const quantity = issueQuantity.value;
  if (quantity === null || !canIssuePart.value || busy.value || pendingActivity.value || historyNeedsRefresh.value || detail.value?.status !== "in_repair"
    || !selectedPart.value || !part.value.location_id) return;
  return startActivity({
    sku: selectedPart.value.sku,
    request: { ...company, repair_id: detail.value.repair_id, location_id: part.value.location_id, quantity,
      product_id: selectedPart.value.product_id, operation_reference: crypto.randomUUID(),
      ...(serialPart.value ? { part_serial: partSerial.value } : {}) },
  });
}

function addLabor() {
  const minutes = laborMinutes.value;
  const hourlyCost = laborRate.value;
  if (busy.value || pendingActivity.value || historyNeedsRefresh.value || detail.value?.status !== "in_repair"
    || minutes === null || hourlyCost === null) return;
  return startActivity({ kind: "labor", request: { ...company, repair_id: detail.value.repair_id,
    minutes, hourly_cost: hourlyCost, operation_reference: crypto.randomUUID() } });
}
function retryActivity() {
  if (busy.value || !pendingActivity.value) return;
  if (activitySettled.value) { clearPendingActivity(pendingActivity.value); return; }
  activityStorageIssue.value = null;
  return sendActivity(pendingActivity.value);
}
function retryActivityHistory() {
  if (busy.value || !historyNeedsRefresh.value) return;
  const repairId = historyNeedsRefresh.value;
  return run(() => refreshActivityHistory(repairId));
}
function confirmRepairInvoice(repairId: string, invoiceId: string) {
  confirmedInvoices.value[repairId] = invoiceId;
  lastInvoice.value = invoiceId;
  if (detail.value?.repair_id === repairId) fee.value = "";
  pendingInvoice.value = null;
  invoiceNotFound.value = false;
  clearInvoiceVisit(repairId);
}

const issueRepairInvoice = (request: RepairInvoiceRequest, retry: boolean) => run(async () => {
  invoiceNotFound.value = false;
  let posted;
  try {
    posted = await api.issueRepairInvoice(request);
    if (!posted?.invoice) throw new ApiError("server", 502, "Missing repair invoice confirmation.");
  } catch (failure) {
    if (!retry && failure instanceof ApiError && !failure.uncertain && failure.status < 500 &&
        failure.code !== "idempotency_conflict") {
      pendingInvoice.value = null;
      clearInvoiceVisit(request.repair_id);
    }
    throw failure;
  }
  confirmRepairInvoice(request.repair_id, posted.invoice);
  if (detail.value?.repair_id === request.repair_id) await refreshActivityHistory(request.repair_id);
});

function invoice() {
  const repair = detail.value;
  const amount = serviceFee.value;
  if (amount === null || !repair || !canIssueInvoice.value || busy.value || pendingInvoiceVisit.value || invoiceNumber.value
    || historyNeedsRefresh.value === repair.repair_id || pendingActivity.value?.request.repair_id === repair.repair_id
    || !["ready", "returned"].includes(repair.status)) return;
  try {
    const current = readInvoiceVisit();
    if (current) { pendingInvoiceVisit.value = current; return; }
    if (!visitReference.test(repair.repair_id)) throw new Error("Invalid repair invoice visit.");
    sessionStorage.setItem(invoiceVisitKey, repair.repair_id);
  } catch { invoiceStorageIssue.value = "blocked"; return; }
  invoiceStorageIssue.value = null;
  pendingInvoiceVisit.value = repair.repair_id;
  const { name, buyer_type, country } = billing.value;
  const details = buyer_type === "b2b" ? { ...billing.value } : { name, buyer_type, country };
  const request = { ...company, repair_id: repair.repair_id, fee: amount, billing: props.billingRequired ? details : undefined };
  pendingInvoice.value = request;
  return issueRepairInvoice(request, false);
}

function checkRepairInvoice() {
  const visit = pendingInvoiceVisit.value;
  if (!visit || busy.value) return;
  if (invoiceStorageIssue.value === "cleanup") { clearInvoiceVisit(visit); return; }
  return run(async () => {
    invoiceNotFound.value = false;
    const result = await api.repairDetail(props.companyId, visit);
    if (result?.repair_id !== visit || (result.invoice !== null && !result.invoice?.trim())) {
      throw new ApiError("server", 502, "Missing exact repair invoice status.");
    }
    if (result.invoice) {
      if (!detail.value) selectRepair(result);
      else if (detail.value.repair_id === visit) detail.value = result;
      confirmRepairInvoice(visit, result.invoice);
    } else {
      // An absent result does not prove the first request could not still finish.
      if (!detail.value) selectRepair(result);
      invoiceNotFound.value = true;
    }
  });
}

function retryExactRepairInvoice() {
  if (busy.value || !pendingInvoice.value || !invoiceNotFound.value || invoiceStorageIssue.value === "cleanup") return;
  return issueRepairInvoice(pendingInvoice.value, true);
}

function reviewInvoiceDraftAgain() {
  if (busy.value || pendingInvoice.value || !pendingInvoiceVisit.value || !invoiceNotFound.value) return;
  clearInvoiceVisit(pendingInvoiceVisit.value);
  invoiceNotFound.value = false;
}
async function print(repairId: string) {
  if (busy.value || printing.value || props.printingAllowed === false || detail.value?.repair_id !== repairId) return;
  const revision = ++printRevision;
  printing.value = true;
  error.value = null;
  try {
    const html = await api.printRepairInvoice(props.companyId, repairId);
    if (revision !== printRevision) return;
    const url = URL.createObjectURL(new Blob([html], { type: "text/html" }));
    try {
      window.open(url, "_blank", "noopener,noreferrer");
    } finally {
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    }
  } catch (e) {
    if (revision === printRevision) error.value = e as ApiError;
  } finally {
    if (revision === printRevision) printing.value = false;
  }
}
const page = (number: number) => run(async () => {
  rows.value = await loadRepairs(number);
});
function applyFilters({ serial, search }: { serial?: string; search?: string }) {
  if (busy.value) return;
  return run(async () => {
    const result = await loadRepairs(1, serial, search);
    rows.value = result;
    if (serial !== undefined) appliedSerial.value = serialSearch.value = serial;
    if (search !== undefined) appliedRecordSearch.value = recordSearch.value = search;
    if (detail.value && !result.repairs.some(row => row.repair_id === detail.value?.repair_id)) detail.value = null;
  });
}
const searchRepairs = (clear = false) => applyFilters({ serial: clear ? "" : serialSearch.value.trim() });
const searchRecords = () => applyFilters({ search: recordSearch.value.trim() });
</script>

<template>
  <section class="space-y-4" data-test="repairs">
    <h2 class="text-xl font-semibold">{{ t("navRepairs") }}</h2>
    <p v-if="rows?.diagnosis_only" :class="card" role="status" data-test="repair-diagnosis-only">{{ t("errors.repair_diagnosis_only") }}</p>
    <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t("errors." + error.code) }}</p>
    <p v-if="activityStorageIssue" role="alert" data-test="repair-part-storage-error">
      {{ t(activityStorageIssue === "cleanup" ? "repairActivityCleanupError" : "repairActivityStorageError") }}
    </p>
    <div v-if="pendingPart" :class="[card, 'space-y-2']" data-test="repair-part-pending">
      <p v-if="!activitySettled" role="status">{{ t("repairPartPending") }} {{ pendingPart.sku }} × {{ pendingPart.request.quantity }}<template v-if="pendingPart.request.part_serial"> · <bdi>{{ pendingPart.request.part_serial }}</bdi></template></p>
      <button type="button" :class="button" :disabled="busy" data-test="repair-part-retry" @click="retryActivity">
        {{ t(activitySettled ? "quoteRetryCleanup" : "repairPartRetry") }}
      </button>
    </div>
    <div v-if="pendingLabor" :class="[card, 'space-y-2']" data-test="repair-labor-pending">
      <p v-if="!activitySettled" role="status">{{ t("repairLaborPending") }} {{ t("repairMinutes") }} {{ pendingLabor.request.minutes }}</p>
      <button type="button" :class="button" :disabled="busy" data-test="repair-labor-retry" @click="retryActivity">
        {{ t(activitySettled ? "quoteRetryCleanup" : "repairLaborRetry") }}
      </button>
    </div>
    <p v-if="intakeStorageIssue" role="alert" data-test="repair-intake-storage-error">
      {{ t(intakeStorageIssue === "cleanup" ? "repairIntakeCleanupError" : "repairIntakeStorageError") }}
    </p>
    <div v-if="pendingIntake" :class="[card, 'space-y-2']" data-test="repair-intake-pending">
      <p v-if="intakeStorageIssue !== 'cleanup'" role="status">
        {{ t(intakeNotFound ? "repairIntakeNotFound" : "repairIntakePending") }}
      </p>
      <button type="button" :class="button" :disabled="busy" data-test="repair-intake-check" @click="checkIntake">
        {{ t(intakeStorageIssue === "cleanup" ? "quoteRetryCleanup" : "repairIntakeCheck") }}
      </button>
    </div>
    <p v-if="confirmedIntake" role="status" data-test="repair-intake-confirmed">
      {{ t("repairIntakeConfirmed") }} <template v-if="confirmedIntake.serial"><bdi>{{ confirmedIntake.serial }}</bdi> · </template><bdi dir="ltr">{{ confirmedIntake.code }}</bdi>
    </p>
    <p v-if="replacementStorageError" role="alert">{{ t(replacementSettled ? "repairActivityCleanupError" : "repairReplacementStorage") }}</p>
    <div v-if="pendingReplacement" :class="[card, 'space-y-2']" data-test="repair-replacement-pending">
      <p v-if="!replacementSettled" role="status">{{ t("repairReplacementPending") }} <bdi>{{ pendingReplacement.removed_serial }}</bdi></p>
      <button type="button" :class="button" :disabled="busy" @click="retryReplacement" data-test="repair-replacement-retry">
        {{ t(replacementSettled ? "quoteRetryCleanup" : "repairReplacementRetry") }}
      </button>
    </div>
    <p v-if="replacementConfirmed" role="status" data-test="repair-replacement-confirmed">
      {{ t("repairReplacementSaved") }} <bdi>{{ replacementConfirmed }}</bdi>
    </p>
    <p v-if="installationStorageError" role="alert">{{ t(installationSettled ? "repairActivityCleanupError" : "repairInstallationStorage") }}</p>
    <div v-if="pendingInstallation" :class="[card, 'space-y-2']" data-test="repair-installation-pending">
      <p v-if="!installationSettled" role="status">{{ t("repairInstallationPending") }} <bdi>{{ pendingInstallation.part_serial }}</bdi></p>
      <button type="button" :class="button" :disabled="busy" @click="retryInstallation" data-test="repair-installation-retry">
        {{ t(installationSettled ? "quoteRetryCleanup" : "repairInstallationRetry") }}
      </button>
    </div>
    <p v-if="installationConfirmed" role="status" data-test="repair-installation-confirmed">
      {{ t("repairInstallationConfirmed") }} <bdi>{{ installationConfirmed }}</bdi>
    </p>
    <p v-if="confirmedPart" role="status" data-test="repair-part-confirmed">
      {{ t("repairPartConfirmed") }} {{ confirmedPart.sku }} × {{ confirmedPart.quantity }} · <bdi>{{ confirmedPart.stockEntry }}</bdi>
      <template v-if="confirmedPart.serial"> · <bdi>{{ confirmedPart.serial }}</bdi></template>
    </p>
    <p v-if="confirmedLabor" role="status" data-test="repair-labor-confirmed">
      {{ t("repairLaborConfirmed") }} {{ t("repairMinutes") }} {{ confirmedLabor.minutes }} · <bdi>{{ confirmedLabor.activityId }}</bdi>
    </p>
    <div v-if="pendingApproval && !busy" :class="[card, 'space-y-2']" data-test="repair-approval-pending">
      <p role="status">{{ t("repairApprovalPending") }} <bdi dir="ltr">{{ approvalUnconfirmed ? detail?.display_code : rows?.repairs.find(r => r.repair_id === pendingApproval?.repair_id)?.display_code }}</bdi></p>
      <button type="button" :class="button" @click="retryApproval" data-test="repair-approval-retry">{{ t("repairApprovalRetry") }}</button>
    </div>
    <p v-if="savedApproval" role="status" data-test="repair-approval-saved">{{ t("repairApprovalSaved") }} <bdi>{{ savedApproval }}</bdi></p>
    <p v-if="invoiceStorageIssue" role="alert" data-test="repair-invoice-storage-error">
      {{ t(invoiceStorageIssue === "cleanup" ? "repairActivityCleanupError" : "repairInvoiceStorageBlocked") }}
    </p>
    <div v-if="pendingInvoiceVisit && !busy" :class="[card, 'space-y-2']" data-test="repair-invoice-pending">
      <p v-if="invoiceStorageIssue !== 'cleanup'" role="status">
        {{ t(invoiceNotFound ? (pendingInvoice ? "repairInvoiceNotFound" : "repairInvoiceMissingAfterReload") : "repairInvoicePending") }}
        <bdi>{{ pendingInvoiceVisit }}</bdi>
      </p>
      <button type="button" :class="button" @click="checkRepairInvoice" data-test="repair-invoice-check">{{ t(invoiceStorageIssue === "cleanup" ? "quoteRetryCleanup" : "repairInvoiceCheck") }}</button>
      <button v-if="invoiceNotFound && pendingInvoice" type="button" :class="button" @click="retryExactRepairInvoice" data-test="repair-invoice-exact-retry">{{ t("repairInvoiceExactRetry") }}</button>
      <button v-else-if="invoiceNotFound" type="button" :class="button" @click="reviewInvoiceDraftAgain" data-test="repair-invoice-review-draft">{{ t("repairInvoiceReviewDraft") }}</button>
    </div>
    <p v-if="lastInvoice" role="status" data-test="repair-invoice-confirmed">
      {{ t("repairInvoiceConfirmed") }} <bdi>{{ lastInvoice }}</bdi>
    </p>
    <div v-if="historyNeedsRefresh && !busy" data-test="repair-history-stale" class="space-y-2">
      <p role="alert">{{ t(confirmedIntake?.repairId === historyNeedsRefresh && !detail ? "repairIntakeHistoryStale" : "repairActivityHistoryStale") }}</p>
      <button type="button" :class="button" data-test="repair-history-retry" @click="retryActivityHistory">{{ t("repairActivityHistoryRetry") }}</button>
    </div>
    <form :class="[card, 'grid gap-2 sm:grid-cols-2']" @submit.prevent="receive">
      <h3 class="font-medium sm:col-span-2">{{ t("repairIntake") }}</h3>
      <small class="sm:col-span-2" role="status">{{ t("draftTeam") }} {{ intakeDraft?t(intakeDraft):"" }}</small>
        <button v-if="canRetryIntakeDraft" type="button" :class="button" data-test="intakeDraft-read-retry" @click="retryIntakeDraft">{{ t("draftReloadSaved") }}</button>
      <label>{{ t("quoteCustomer") }}
        <select v-model="intake.customer_id" :class="input" :disabled="intakeLocked" required>
          <option value="">–</option>
          <option v-for="customer in customers" :key="customer.customer_id" :value="customer.customer_id">{{ customer.display_name }}</option>
        </select>
      </label>
      <label>{{ t("repairDevice") }}<input v-model="intake.device" :class="input" :disabled="intakeLocked" maxlength="140" required></label>
      <label>{{ t("trackingSerialNumber") }}<input v-model="intake.serial_number" :class="input" :disabled="intakeLocked" maxlength="80" required></label>
      <label>{{ t("repairCondition") }}<textarea v-model="intake.intake_condition" :class="input" :disabled="intakeLocked" maxlength="500" required></textarea></label>
      <button :class="button" data-test="repair-intake-submit" :disabled="intakeLocked">
        {{ t(intakeNotFound ? "repairIntakeRetry" : "repairIntake") }}
      </button>
    </form>
    <form :class="[card, 'flex flex-wrap items-end gap-2']" @submit.prevent="searchRepairs()">
      <label>{{ t("repairSerialSearch") }}
        <input v-model="serialSearch" :class="input" maxlength="80" dir="ltr" autocomplete="off"
          :disabled="busy" data-test="repair-serial-search" />
      </label>
      <button :class="button" :disabled="busy || !serialSearch.trim()" data-test="repair-search-submit">{{ t("ordersSearch") }}</button>
      <button v-if="serialSearch || appliedSerial" type="button" :class="button" :disabled="busy"
        data-test="repair-search-clear" @click="searchRepairs(true)">{{ t("ordersSearchClear") }}</button>
    </form>
    <SerialLookup v-if="appliedSerial" :company="companyId" :scanned="appliedSerial" />
    <p v-if="appliedSerial && !rows?.repairs.length" role="status" data-test="repair-search-empty">{{ t("repairSerialEmpty") }}</p>
    <form class="flex flex-wrap gap-2" @submit.prevent="searchRecords">
      <input class="field flex-1 basis-40" type="search" :aria-label="t('recordSearch')" v-model="recordSearch"
        :placeholder="t('recordSearch')" :disabled="busy" maxlength="140"/>
      <button type="submit" :class="button" :disabled="busy" data-test="repair-record-search-submit">{{ t("ordersSearch") }}</button>
    </form>
    <p v-if="rows && !rows.repairs.length" class="panel subtle">{{ t("noRecords") }}</p>
    <ul v-if="rows?.repairs.length" :class="[card, 'space-y-2']">
      <li v-for="repair in rows.repairs" :key="repair.repair_id" data-test="repair-row">
        <button type="button" :class="button" :disabled="busy" :aria-pressed="detail?.repair_id === repair.repair_id" @click="openRepair(repair)">
          <span class="min-w-0 flex-1 basis-60">
            <bdi dir="ltr" class="code">{{ repair.display_code }}</bdi> <bdi>{{ repair.device }}</bdi>
            <span class="block font-normal">
              <bdi dir="ltr" class="code">{{ repair.serial_number }}</bdi> · <bdi>{{ nameOf(repair.customer_id) }}</bdi>
            </span>
          </span>
          <span class="stage">{{ t("repairStatus." + repair.status) }}</span>
        </button>
      </li>
      <li class="flex gap-2">
        <button v-if="rows.page > 1" type="button" :class="button" :disabled="busy" @click="page(rows.page - 1)">{{ t("reportPrevious") }}</button>
        <button v-if="rows.has_more" type="button" :class="button" :disabled="busy" @click="page(rows.page + 1)">{{ t("reportNext") }}</button>
      </li>
    </ul>
    <article v-if="detail" :class="[card, 'space-y-3']" data-test="repair-detail">
      <h3 class="font-semibold"><bdi dir="ltr" class="code">{{ detail.display_code }}</bdi> {{ detail.device }} · <span class="code">{{ detail.serial_number }}</span></h3>
      <p>{{ t("repairStatus." + detail.status) }} · {{ detail.intake_condition }}</p>
      <p v-if="detail.diagnosis">{{ t("repairDiagnosis") }} · {{ detail.diagnosis }}</p>
      <section v-if="detail.requires_approval" class="space-y-1 rounded border p-3" data-test="repair-approval-summary">
        <h4 class="font-medium">{{ t("repairCustomerApproval") }}</h4>
        <template v-if="currentApproval">
          <p>{{ t("repairApprovalLimit") }} <bdi>{{ currentApproval.max_gross }} {{ currentApproval.currency }}</bdi></p>
          <ul v-if="currentApproval.parts.length">
            <li v-for="line in currentApproval.parts" :key="line.product_id">
              <bdi>{{ line.sku ?? line.product_id }}</bdi> × {{ line.quantity }} ·
              <span data-test="repair-approval-remaining">{{ t("repairApprovalRemaining") }} {{ approvedRemaining(line.product_id, line.quantity) }}</span>
            </li>
          </ul>
          <p>{{ t("repairApprovalReference") }} <bdi class="break-all">{{ currentApproval.approval_id }}</bdi></p>
        </template>
        <p v-else role="status">{{ t("repairApprovalMissing") }}</p>
        <form v-if="detail.status !== 'returned' && !invoiceNumber" @submit.prevent="recordApproval" data-test="repair-approval-form" autocomplete="off">
          <fieldset :disabled="busy || !!pendingApproval || !!historyNeedsRefresh" class="space-y-2">
            <legend class="font-medium">{{ t("repairApprovalRecord") }}</legend>
            <p>{{ t("repairApprovalPrivacy") }}</p>
            <div class="grid gap-2 sm:grid-cols-2">
              <label>{{ t("repairApprovalTime") }}
                <input v-model.trim="approvalDraft.approved_at" :class="input" required maxlength="25" dir="ltr"
                  placeholder="2026-12-13T14:00:00+02:00" data-test="repair-approval-time">
              </label>
              <label>{{ t("repairApprovalChannel") }}
                <select v-model="approvalDraft.channel" :class="input" required data-test="repair-approval-channel">
                  <option value="">–</option>
                  <option v-for="channel in ['in_person', 'phone', 'email', 'written']" :key="channel" :value="channel">
                    {{ t("repairApprovalChannels." + channel) }}
                  </option>
                </select>
              </label>
              <label>{{ t("repairApprovalEvidence") }}
                <input v-model.trim="approvalDraft.evidence_reference" :class="input" required maxlength="80"
                  data-test="repair-approval-evidence">
              </label>
              <label>{{ t("repairApprovalAmount") }} ({{ detail.currency }})
                <input v-model.trim="approvalDraft.max_gross" :class="input" inputmode="decimal" dir="ltr" required maxlength="16"
                  :aria-invalid="approvalDraft.max_gross !== '' && approvedAmount === null" data-test="repair-approval-amount">
                <span v-if="approvalDraft.max_gross !== '' && approvedAmount === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("repairApprovalInvalidAmount") }}</span>
              </label>
            </div>
            <ActiveSkuPicker :key="detail.repair_id + '-approval'" v-model="approvalSku" :company-id="companyId" :products="products"
              search-test="repair-approval-part" select-test="repair-approval-product" :input-class="input" :button-class="button" />
            <label>{{ t("quantity") }}<input v-model="approvalQty" :class="input" type="text" inputmode="numeric"
              dir="ltr" :aria-invalid="!validApprovalQuantity" data-test="repair-approval-quantity">
              <span v-if="!validApprovalQuantity" class="block text-sm text-red-800 dark:text-red-300">{{ t("repairWholePartQuantity", { maximum: 10000 }) }}</span>
            </label>
            <button type="button" :disabled="!validApprovalPart" :class="button" data-test="repair-approval-add-part"
              @click="stageApprovalPart">{{ t("repairApprovalAddPart") }}</button>
            <ul v-if="approvalParts.length">
              <li v-for="(line, index) in approvalParts" :key="line.product_id">
                <bdi>{{ line.sku }}</bdi> × {{ line.quantity }}
                <button type="button" :class="button" @click="approvalParts.splice(index, 1)">{{ t("repairApprovalRemovePart") }}</button>
              </li>
            </ul>
            <label class="block"><input v-model="approvalDraft.confirmed" type="checkbox" required data-test="repair-approval-attest">
              {{ t("repairApprovalAttest") }}</label>
            <button :disabled="!validApproval" :class="button" data-test="repair-approval-submit">{{ t("repairApprovalSave") }}</button>
          </fieldset>
        </form>
      </section>
      <p>{{ t("repairPartsCost") }} {{ detail.parts_cost }} {{ detail.currency }} · {{ t("repairLaborCost") }} {{ detail.labor_cost }} {{ detail.currency }}</p>
      <ul v-if="detail.activities.length" class="space-y-1 text-sm">
        <li v-for="entry in detail.activities" :key="entry.activity_id">
          <template v-if="entry.kind === 'parts'">
            {{ entry.sku ?? skuOf(entry.product_id) }} × {{ entry.quantity }} · <bdi class="code">{{ entry.stock_entry }}</bdi>
            <p v-if="entry.part_serial">{{ t("repairScannedPart") }}: <bdi>{{ entry.part_serial }}</bdi></p>
            <p data-test="repair-stock-issue-state">{{ t(entry.stock_issue_state === "posted" && hasInstallation(entry.activity_id)
              ? "repairInstallationStockLinked" : "repairStockIssue." + (entry.stock_issue_state ?? "unverified")) }}</p>
            <button v-if="canRecordInstallation(entry)" type="button" :class="button"
              :disabled="busy || !!pendingActivity || !!pendingInstallation || !!historyNeedsRefresh"
              @click="openInstallation(entry.activity_id)" data-test="repair-installation-open">{{ t("repairInstallationRecord") }}</button>
          </template>
          <template v-else>{{ t("repairMinutes") }} {{ entry.minutes }} · {{ t("repairHourlyCost") }} {{ entry.hourly_cost }} {{ detail.currency }}</template>
        </li>
      </ul>
      <form v-if="installationIssue && canRecordInstallation(installationIssue)" class="space-y-2" data-test="repair-installation-form" @submit.prevent="recordInstallation">
        <fieldset :disabled="busy || !!pendingInstallation || !!historyNeedsRefresh" class="space-y-2">
          <legend>{{ t("repairInstallationRecord") }}</legend>
          <label>{{ t("repairScannedPart") }}
            <input v-model.trim="installationDraft.serial" :class="input" required maxlength="80" dir="ltr" autocomplete="off" data-test="repair-installation-serial">
          </label>
          <label>{{ t("repairApprovalEvidence") }}
            <input v-model.trim="installationDraft.evidence" :class="input" required maxlength="80" autocomplete="off" data-test="repair-installation-evidence">
          </label>
          <label class="block">
            <input v-model="installationDraft.checked" type="checkbox" required data-test="repair-installation-attest"> {{ t("repairInstallationAttest") }}
          </label>
          <button :class="button" :disabled="!validInstallation || !!pendingActivity" data-test="repair-installation-submit">{{ t("save") }}</button>
        </fieldset>
      </form>
      <section v-if="detail.installations?.length" data-test="repair-installations">
        <h4>{{ t("repairInstallationHistory") }}</h4>
        <p>{{ t("repairInstallationLimit") }}</p>
        <ul class="space-y-2">
          <li v-for="record in detail.installations" :key="record.installation_id">
            <p><bdi>{{ record.part_serial }}</bdi> · <bdi>{{ record.stock_entry }}</bdi> · <bdi>{{ record.evidence_reference }}</bdi></p>
            <p><bdi>{{ record.recorded_by }}</bdi> · <bdi>{{ displayDate(record.recorded_at) }}</bdi></p>
            <p v-if="record.stock_issue_state !== 'posted'">{{ t("repairStockIssue." + record.stock_issue_state) }}</p>
            <RepairReplacementPreview v-else-if="canPostRepair && detail.status === 'in_repair'
              && !detail.replacements?.some(item => item.installation_id === record.installation_id)"
              :key="detail.repair_id + ':' + record.installation_id"
              :company-id="companyId" :repair-id="detail.repair_id" :installation-id="record.installation_id"
              :button="button" :input="input" :disabled="replacementBlocked"
              @confirm="recordReplacement(record.installation_id, $event)" />
          </li>
        </ul>
      </section>
      <section v-if="detail.replacements?.length" class="space-y-2" data-test="repair-replacements">
        <h4 class="font-semibold">{{ t("repairReplacementHistory") }}</h4>
        <p>{{ t("repairReplacementHistoryNote") }}</p>
        <ul class="space-y-2">
          <li v-for="record in detail.replacements" :key="record.replacement_id"
            class="rounded border border-slate-300 p-2 text-sm dark:border-slate-600" data-test="repair-replacement-row">
            <h5 class="font-medium"><bdi>{{ record.slot }}</bdi></h5>
            <dl class="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
              <dt>{{ t("repairReplacementRemoved") }}</dt><dd><bdi class="code break-all">{{ record.removed_serial }}</bdi></dd>
              <dt>{{ t("repairReplacementInstalled") }}</dt><dd><bdi class="code break-all">{{ record.installed_serial }}</bdi></dd>
              <dt>{{ t("repairReplacementBefore") }}</dt><dd><bdi class="code break-all">{{ record.before_check_id }}</bdi></dd>
              <dt>{{ t("repairReplacementAfter") }}</dt><dd><bdi class="code break-all">{{ record.after_check_id }}</bdi></dd>
              <dt>{{ t("repairApprovalEvidence") }}</dt><dd><bdi class="code break-all">{{ record.evidence_reference }}</bdi></dd>
            </dl>
            <p class="mt-1"><bdi>{{ record.recorded_by }}</bdi> · <bdi>{{ displayDate(record.recorded_at) }}</bdi></p>
            <p v-if="record.stock_issue_state !== 'posted'" class="mt-1 text-amber-900 dark:text-amber-200">
              {{ t("repairStockIssue." + record.stock_issue_state) }}
            </p>
          </li>
        </ul>
      </section>
      <button v-if="detail.status === 'received'" type="button" :class="button" :disabled="busy" @click="advance('in_repair')">{{ t("repairStart") }}</button>
      <template v-if="detail.status === 'in_repair'">
        <form v-if="canPostRepair" class="space-y-2" @submit.prevent="addPart">
          <ActiveSkuPicker :key="detail.repair_id" v-model="selectedPart" :company-id="companyId" :products="products"
            search-test="repair-part" select-test="repair-part-product" :input-class="input" :button-class="button" required />
          <div class="flex flex-wrap items-end gap-2">
            <label>{{ t("colShelf") }}
              <select v-model="part.location_id" :class="input" required data-test="repair-part-shelf">
                <option value="">–</option>
                <option v-for="shelf in shelves" :key="shelf.location_id" :value="shelf.location_id">{{ shelf.warehouse_name }} · {{ shelf.location_code }}</option>
              </select>
            </label>
            <label>{{ t("quantity") }}<input v-model="part.quantity" type="text" inputmode="numeric" dir="ltr" :readonly="serialPart"
              :aria-invalid="!serialPart && selectedPartRemaining > 0 && !validIssueQuantity"
              :class="input" required data-test="repair-part-quantity">
              <span v-if="!serialPart && selectedPartRemaining > 0 && !validIssueQuantity" class="block text-sm text-red-800 dark:text-red-300">
                {{ t("repairWholePartQuantity", { maximum: selectedPartRemaining }) }}
              </span>
            </label>
            <label v-if="serialPart && detail.requires_approval">{{ t("repairScannedPart") }}
              <input v-model.trim="partSerial" :class="input" :disabled="busy || !!pendingActivity || !!historyNeedsRefresh || !part.location_id"
                dir="ltr" autocomplete="off" maxlength="80" required data-test="repair-part-serial">
            </label>
            <button :class="button" :disabled="busy || !canIssuePart || !selectedPart || !!pendingActivity || !!historyNeedsRefresh">{{ t("repairUsePart") }}</button>
          </div>
          <p v-if="unsupportedSerialPart" role="status">{{ t("repairScannedBatchUnsupported") }}</p>
          <p v-else-if="serialPart && !detail.requires_approval" role="status">{{ t("repairScannedApprovalProfile") }}</p>
        </form>
        <form class="flex flex-wrap items-end gap-2" @submit.prevent="addLabor">
          <label>{{ t("repairMinutes") }}
            <input v-model="labor.minutes" type="text" inputmode="numeric" dir="ltr" :class="input" required
              :aria-invalid="laborMinutes === null" data-test="repair-labor-minutes">
            <span v-if="laborMinutes === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("repairInvalidMinutes") }}</span>
          </label>
          <label>{{ t("repairHourlyCost") }}
            <input v-model="labor.hourly_cost" type="text" inputmode="decimal" dir="ltr" :class="input" required
              :aria-invalid="labor.hourly_cost !== '' && laborRate === null" data-test="repair-labor-rate">
            <span v-if="labor.hourly_cost !== '' && laborRate === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("repairInvalidHourlyCost") }}</span>
          </label>
          <button :class="button" :disabled="busy || !!pendingActivity || !!historyNeedsRefresh || laborMinutes === null || laborRate === null">{{ t("repairRecordLabor") }}</button>
        </form>
        <form class="space-y-2" @submit.prevent="advance('ready')">
          <label>{{ t("repairDiagnosis") }}<textarea v-model="diagnosis" maxlength="1000" :class="input" required></textarea></label>
          <button :class="button" :disabled="busy || historyNeedsRefresh === detail.repair_id || pendingActivity?.request.repair_id === detail.repair_id || pendingInstallation?.repair_id === detail.repair_id || pendingComponentCheckRepair === detail.repair_id || pendingReplacement?.repair_id === detail.repair_id">{{ t("repairFinish") }}</button>
        </form>
      </template>
      <button v-if="detail.status === 'ready'" type="button" :class="button"
        :disabled="busy || historyNeedsRefresh === detail.repair_id || pendingActivity?.request.repair_id === detail.repair_id"
        @click="advance('returned')">{{ t("repairHandOver") }}</button>
      <WhatsAppShare :phone="detail.customer_phone" :summary="repairSummary(detail)"
        :disabled="busy || historyNeedsRefresh === detail.repair_id" />
      <button v-if="invoiceNumber" type="button" :class="button" :disabled="busy || printing || printingAllowed === false" :aria-busy="printing" data-test="repair-invoice-print" @click="print(detail.repair_id)">{{ t("invoicePrint") }} · {{ invoiceNumber }}</button>
      <form v-else-if="canIssueInvoice && ['ready', 'returned'].includes(detail.status)" class="grid gap-2 sm:grid-cols-2" @submit.prevent="invoice">
        <label>{{ t("repairFee") }}
          <input v-model="fee" type="text" inputmode="decimal" dir="ltr" :class="input" required
            :aria-invalid="fee !== '' && serviceFee === null" data-test="repair-service-fee">
          <span v-if="fee !== '' && serviceFee === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("repairInvalidFee") }}</span>
        </label>
        <template v-if="billingRequired">
          <label>{{ t("billingName") }}<input v-model="billing.name" :class="input" maxlength="140" required></label>
          <label>{{ t("billingCountry") }}<input v-model="billing.country" :class="input" maxlength="2" minlength="2" required></label>
          <label>{{ t("billingBuyerType") }}
            <select v-model="billing.buyer_type" :class="input">
              <option value="b2c">{{ t("billingConsumer") }}</option>
              <option value="b2b">{{ t("billingBusiness") }}</option>
            </select>
          </label>
          <template v-if="billing.buyer_type === 'b2b'">
            <label>{{ t("billingVatId") }}<input v-model="billing.vat_id" maxlength="25" :class="input"></label>
            <label>{{ t("billingVerification") }}<input v-model="billing.verification_reference" maxlength="140" :class="input"></label>
          </template>
        </template>
        <button :class="button" :disabled="serviceFee === null || !!pendingInvoiceVisit || busy || historyNeedsRefresh === detail.repair_id || pendingActivity?.request.repair_id === detail.repair_id">{{ t("invoiceIssue") }}</button>
      </form>
    </article>
    <RepairComponentCheck :company-id="companyId" :user-login="userLogin" :repair="detail" :products="products"
      :enabled="canPostRepair" :disabled="busy || !!pendingInstallation || !!pendingActivity || !!historyNeedsRefresh || !!pendingReplacement"
      :input="input" :button="button" :card="card" @pending="pendingComponentCheckRepair = $event" />
  </section>
</template>
