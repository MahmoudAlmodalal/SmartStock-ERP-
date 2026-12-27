<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from "vue";
import { api, ApiError, isStockQuantity, type DeliveryLine, type DeliveryScope, type ReceiptResult, type Product, type Location } from "./api";
import { io, type Socket } from "socket.io-client";
import {draftQueue,type Mutation} from "./draftQueue";
import Scanner from "./Scanner.vue";
import SerialInput from "./SerialInput.vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { observedUnits } from "./blind-count-draft";
import { t } from "./i18n";

const props = defineProps<{ company: string; delivery:string; initialShelf:string; login: string; products: Product[]; locations: Location[]; blocked: boolean }>();
const emit = defineEmits<{ posted: [] }>();
const createId = () => crypto.randomUUID();
let reference = createId();
let manualEditRevision = 0;
let activeBarcodeLookup: AbortController | undefined;
function invalidatePendingScans() {
  manualEditRevision++;
  activeBarcodeLookup?.abort();
  activeBarcodeLookup = undefined;
}
function changeShelf() {
  invalidatePendingScans();
  clearTracking();
}
const draft = ref(props.delivery);
const shelf = ref(props.initialShelf);
const product = ref("");
const batch = ref("");
const serials = ref("");
const quantityEntry = ref("1");
const maxDeliveryQuantity = 999_999;
const quantity = computed(() => {
  const units = observedUnits(quantityEntry.value);
  return units !== null && units >= 1 && units <= maxDeliveryQuantity ? units : null;
});
type Vault=Awaited<ReturnType<typeof draftQueue>>;
type Entry=Awaited<ReturnType<Vault["list"]>>[number];
let vault:Vault|undefined;
const pending=ref<Entry[]>([]);
const storageError=ref(false);
const chosen = computed(() => items.value.find(p => p.product_id === product.value));
const scans = computed(() => serials.value.split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean));
const invalidSerials = computed(() => !!chosen.value?.tracking?.includes("serial") &&
  (scans.value.length !== quantity.value || new Set(scans.value.map(s => s.toLowerCase())).size !== quantity.value));
const extra = ref<Product[]>([]);
const items = computed(() => [...props.products,...extra.value.filter(x=>!props.products.some(y=>y.product_id===x.product_id))]);
const location = computed(() => props.locations.find(l => l.location_id === shelf.value));
const scope = ref<DeliveryScope>();
const scopeReady = ref(false);
const readBusy = ref(false);
const firstReadError = ref("");
const readbackRequired = ref(false);
type ReadbackWitness = { id?: string; operationRef?: string; minimumRevision: number };
let waitingForDrafts: (ReadbackWitness | undefined)[] = [];
type PostedWitness = { id: string; operationRef: string; minimumRevision: number; movementId?: string };
const waitingForPosted = ref<PostedWitness[]>([]);
const uncertainOperationRef = ref("");

const unverifiedRead = ref(false);
const lines = ref<DeliveryLine[]>([]);
const supervisor = ref(false);
const busy = ref(false);
const supervisorReference = ref("");
const supervisorCheckBusy = ref(false);
const supervisorCheck = ref<ReceiptResult | "unresolved">();
const supervisorReceipt = computed(() => typeof supervisorCheck.value === "object" ? supervisorCheck.value : undefined);
let supervisorCheckTicket = 0;
let supervisorCheckedAfterRead = -1;
const requestedSupervisorReference = computed(() => supervisorReference.value.trim().toLowerCase());
const validSupervisorReference = computed(() =>
  /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(requestedSupervisorReference.value));
const error = ref("");
const batchRequired = computed(() => chosen.value?.tracking?.includes("batch") ?? false);
const serialsRequired = computed(() => chosen.value?.tracking?.includes("serial") ?? false);
const scannedSerials = computed(() => serials.value.split(/[\n,]+/).map(value => value.trim()).filter(Boolean));
const serialCountMatches = computed(() => scannedSerials.value.length === quantity.value
  && new Set(scannedSerials.value.map(value => value.toLowerCase())).size === quantity.value);
const canSave = computed(() => !!chosen.value && !!scope.value && scopeReady.value && !readbackRequired.value && !!location.value?.active
  && location.value.warehouse_id === scope.value.warehouse && !busy.value && !staleEdit.value
  && quantity.value !== null
  && (!batchRequired.value || !!batch.value.trim())
  && (!serialsRequired.value || serialCountMatches.value));
function clearTracking() {
  batch.value = "";
  serials.value = "";
}
const editableProduct = computed<SkuSelection | null>({
  get: () => chosen.value ?? null,
  set: next => {
    if (next?.product_id === product.value || busy.value || readbackRequired.value) return;
    if (next && !items.value.some(p => p.product_id === next.product_id)) {
      if (!next.unit_code || !next.name) return;
      extra.value.push({ ...next, name: next.name, unit_code: next.unit_code, active: true });
    }
    invalidatePendingScans();
    product.value = next?.product_id ?? "";
    clearTracking();
    quantityEntry.value = "1";
  },
});
const failures = ref<Record<string,string>>({});
const edit = ref<DeliveryLine>();
const staleEdit = computed(() => {
  const original = edit.value;
  if (!original) return false;
  const current = lines.value.find(line => line.id === original.id);
  return !current || current.revision !== original.revision || current.assignee !== props.login || current.result !== null;
});
function cancelEdit() {
  invalidatePendingScans();
  product.value = "";
  clearTracking();
  quantityEntry.value = "1";
  edit.value = undefined;
  reference = createId();
}
const transfer = ref<DeliveryLine>();
const target = ref("");
const reason = ref("");
const mine = computed(() => lines.value.filter(l => l.assignee === props.login && !l.result));
const message = (e: unknown) => t(e instanceof ApiError ? "errors."+e.code : "loadFailed");
let timer: ReturnType<typeof setInterval>;
let socket:Socket|undefined;
let revision = 0;
function validDeliveryRead(data: Awaited<ReturnType<typeof api.delivery>>, active: DeliveryScope): boolean {
  if (!data || typeof data.supervisor !== "boolean" || !Array.isArray(data.lines)) return false;
  const seen = new Set<string>();
  return data.lines.every(line => {
    if (!line || typeof line.id !== "string" || !line.id || seen.has(line.id) ||
        !Number.isSafeInteger(line.revision) || line.revision < 1 || typeof line.assignee !== "string" ||
        !Array.isArray(line.history) || !line.request || line.request.company_id !== active.company_id ||
        line.request.warehouse_id !== active.warehouse || !nonBlank(line.request.operation_ref) ||
        typeof line.request.product_id !== "string" ||
        typeof line.request.location_id !== "string" || !isStockQuantity(line.request.quantity) ||
        Number(line.request.quantity) <= 0 ||
        (line.result !== null && (!line.result || typeof line.result !== "object" || Array.isArray(line.result)))) return false;
    seen.add(line.id);
    return true;
  });
}

function expectedSavedLine(body: Record<string, unknown>, acknowledgement: DeliveryLine): ReadbackWitness | undefined {
  const requestedId = nonBlank(body.id) ? body.id : undefined;
  const operationRef = body.action === "add" && nonBlank(body.reference) ? body.reference : undefined;
  // A new draft's identity comes from the reference we sent, not an unrelated reply.
  const returnedId = nonBlank(acknowledgement?.id) && (!operationRef || acknowledgement.request?.operation_ref === operationRef)
    ? acknowledgement.id : undefined;
  const id = requestedId ?? returnedId;
  const before = typeof body.revision === "number" && Number.isSafeInteger(body.revision) ? body.revision : 0;
  const acknowledgedRevision = id && returnedId === id && Number.isSafeInteger(acknowledgement.revision) ? acknowledgement.revision : 0;
  if (id || operationRef) return { id, operationRef, minimumRevision: Math.max(1, before + 1, acknowledgedRevision) };
}

function observedSavedLine(lines: DeliveryLine[], witness?: ReadbackWitness): boolean {
  return !!witness && lines.some(line => line.revision >= witness.minimumRevision &&
    (!witness.id || line.id === witness.id) && (!witness.operationRef || line.request.operation_ref === witness.operationRef));
}

function nonBlank(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function postedMovement(line: DeliveryLine): string | undefined {
  const result = line.result;
  return result?.operation_ref === line.request.operation_ref && nonBlank(result?.movement_id)
    ? result.movement_id : undefined;
}

function expectedPostedLine(line: DeliveryLine, acknowledgement?: DeliveryLine): PostedWitness {
  const { id, revision, request: { operation_ref: operationRef } } = line;
  const sameLine = acknowledgement?.id === id && acknowledgement.request?.operation_ref === operationRef;
  const acknowledgedRevision = sameLine && Number.isSafeInteger(acknowledgement.revision) ? acknowledgement.revision : 0;
  const result = sameLine ? acknowledgement.result : null;
  const movementId = result?.operation_ref === operationRef && nonBlank(result?.movement_id)
    ? result.movement_id : undefined;
  return { id, operationRef, minimumRevision: Math.max(revision + 1, acknowledgedRevision), movementId };
}

function observedPostedLines(lines: DeliveryLine[], witnesses: PostedWitness[]): boolean {
  return witnesses.every(witness => lines.some(line => line.id === witness.id &&
    line.revision >= witness.minimumRevision && line.request.operation_ref === witness.operationRef &&
    line.result?.operation_ref === witness.operationRef && nonBlank(line.result?.movement_id) &&
    (!witness.movementId || line.result.movement_id === witness.movementId)));
}

function matchingSupervisorReceipt(safeLines: DeliveryLine[], operationRef: string): ReceiptResult | undefined {
  const candidates = safeLines.filter(line => line.request.operation_ref === operationRef);
  if (candidates.length !== 1) return;
  const { request, result } = candidates[0]!;
  if (result?.operation_ref === operationRef && nonBlank(result.movement_id) &&
      result.product_id === request.product_id && result.warehouse_id === request.warehouse_id &&
      result.location_id === request.location_id && result.quantity === request.quantity &&
      result.unit === request.expected_unit_code) return result;
}

function resetSupervisorCheck() {
  supervisorCheckTicket++;
  supervisorCheckedAfterRead = -1;
  supervisorCheck.value = undefined;
  supervisorCheckBusy.value = false;
}

async function checkSupervisorReceipt() {
  const active = scope.value;
  if (!active || !supervisorCheckAvailable.value || !validSupervisorReference.value || supervisorCheckBusy.value) return;
  const operationRef = requestedSupervisorReference.value;
  const ticket = ++supervisorCheckTicket;
  const current = () => ticket === supervisorCheckTicket && scope.value === active &&
    supervisorCheckAvailable.value && requestedSupervisorReference.value === operationRef;
  supervisorCheck.value = undefined;
  supervisorCheckBusy.value = true;
  try {
    // Recheck the server-side assignment on this exact delivery before showing a receipt.
    const data = await api.delivery(active, "no-store");
    if (!current()) return;
    if (!validDeliveryRead(data, active)) supervisorCheck.value = "unresolved";
    else if (!data.supervisor) supervisor.value = false;
    else {
      supervisorCheck.value = matchingSupervisorReceipt(data.lines, operationRef) ?? "unresolved";
      supervisorCheckedAfterRead = revision;
    }
  } catch (e) {
    if (!current()) return;
    if (e instanceof ApiError && [401, 403].includes(e.status)) {
      close();
      vault=undefined;pending.value=[];storeVersion++;
      error.value = message(e);
    } else supervisorCheck.value = "unresolved";
  } finally {
    if (ticket === supervisorCheckTicket) supervisorCheckBusy.value = false;
  }
}

function recheckSupervisorEvidence(readId: number, latest?: DeliveryLine[]) {
  const checked = supervisorReceipt.value;
  // A background read already in flight before the explicit check cannot supersede it.
  if (!checked || readId <= supervisorCheckedAfterRead) return;
  const current = latest && matchingSupervisorReceipt(latest, checked.operation_ref);
  if (current?.movement_id !== checked.movement_id || current.product_id !== checked.product_id ||
      current.warehouse_id !== checked.warehouse_id || current.location_id !== checked.location_id ||
      current.quantity !== checked.quantity || current.unit !== checked.unit) {
    supervisorCheck.value = "unresolved";
  }
}

function stopDeliveryWatch() {
  clearInterval(timer);
  socket?.disconnect();
  socket=undefined;
}

async function refresh() {
  const active = scope.value;
  if (!active) return;
  const firstRead = !scopeReady.value;
  const readback = readbackRequired.value;
  const trackedRead = firstRead || readback;
  if (trackedRead && readBusy.value) return;
  const id = ++revision;
  if (trackedRead) readBusy.value = true;
  if (firstRead) firstReadError.value = "";
  try {
    const data = await api.delivery(active);
    if (id !== revision) return;
    if (!validDeliveryRead(data, active)) {
      // A partial reply cannot authorize editing or confirming stale rows.
      // Leave the unsent editor values alone until the same delivery is read.
      unverifiedRead.value = true;
      scopeReady.value = false;
      lines.value = [];
      supervisor.value = false;
      stopDeliveryWatch();
      if (!readback) firstReadError.value = t("loadFailed");
      return;
    }
    // An HTTP success can still contain a list from before the saved revision.
    // Keep the read-only retry until that specific line is observable.
    if (readback) {
      const observed = waitingForPosted.value.length
        ? observedPostedLines(data.lines, waitingForPosted.value)
        : waitingForDrafts.length > 0 && waitingForDrafts.every(witness => observedSavedLine(data.lines, witness));
      if (!observed) return;
    }
    recheckSupervisorEvidence(id, data.lines);
    unverifiedRead.value = false;
    lines.value = data.lines;
    supervisor.value = data.supervisor;
    if (readback) {
      readbackRequired.value = false;
      waitingForDrafts = [];
      waitingForPosted.value = [];
      uncertainOperationRef.value = "";
    }
    if (firstRead) {
      scopeReady.value = true;
      watchDelivery(active);
    }
  } catch (e) {
    if (id !== revision) return;
    recheckSupervisorEvidence(id);
    if (e instanceof ApiError && [401,403].includes(e.status)) {
      close();vault=undefined;pending.value=[];storeVersion++;
      error.value = message(e);
    } else if (firstRead && !readback) firstReadError.value = message(e);
    else if (!readback) error.value = message(e);
  } finally {
    if (trackedRead && id === revision) readBusy.value = false;
  }
}
function close() {
  invalidatePendingScans();
  resetSupervisorCheck();
  supervisorReference.value = "";
  stopDeliveryWatch();
  revision++;
  scope.value = undefined;
  scopeReady.value = false;
  readBusy.value = false;
  firstReadError.value = "";
  readbackRequired.value = false;
  waitingForDrafts = [];
  waitingForPosted.value = [];
  uncertainOperationRef.value = "";
  unverifiedRead.value = false;
  reference = createId();
  product.value = batch.value = serials.value = "";
  quantityEntry.value = "1";
  lines.value = [];
  transfer.value = edit.value = undefined;
  supervisor.value = false;
  failures.value = {};
}
async function open() {
  if (busy.value || !location.value || !draft.value.trim()) return;
  close();
  scope.value = { company_id:props.company, warehouse:location.value.warehouse_id, delivery:draft.value.trim() };
  error.value = "";
  await refresh();
}
function watchDelivery(current: DeliveryScope) {
  const site=document.getElementById("app")?.dataset.site;
  if(site){
    socket=io(window.location.origin+"/"+site,{withCredentials:true,reconnectionAttempts:3});
    socket.on("connect",()=>{ if(canRefreshInBackground()) void refresh(); });
    socket.on("smartstock_delivery_changed",(event:{delivery:string})=>{
      if(event?.delivery===current.delivery && canRefreshInBackground()) void refresh();
    });
  }
  timer = setInterval(() => { if (canRefreshInBackground() && !document.hidden) refresh(); },3000);
}
function canRefreshInBackground() {
  return !busy.value && !readbackRequired.value && !unverifiedRead.value && !supervisorCheckBusy.value;
}
let storeVersion=0;
let syncing=false;
const online=ref(navigator.onLine);
const supervisorCheckAvailable = computed(() => !!scope.value && scopeReady.value && supervisor.value &&
  !readbackRequired.value && !busy.value && !props.blocked && online.value);
watch(supervisorReference, resetSupervisorCheck, { flush: "sync" });
watch(supervisorCheckAvailable, ready => { if (!ready) resetSupervisorCheck(); }, { flush: "sync" });
watch(()=>location.value?.warehouse_id,async warehouse=>{
  const version=++storeVersion;
  vault=undefined;
  pending.value=[];
  storageError.value=false;
  if(!warehouse || !navigator.onLine) return;
  try{
    const db=await draftQueue(props.company,warehouse);
    const entries=await db.list();
    if(version!==storeVersion) return;
    vault=db;
    pending.value=entries;
  }catch{if(version===storeVersion) storageError.value=true;}
},{immediate:true});
async function syncLocal(entries:Entry[],discard=false){
  const db=vault;
  if(!db || busy.value || syncing || (!discard && (!navigator.onLine || readbackRequired.value || unverifiedRead.value))) return;
  if(discard && !window.confirm(t("discardLocal"))) return;
  syncing=busy.value=true;
  const active = scope.value;
  const acknowledged: (ReadbackWitness | undefined)[] = [];
  let finished = false;
  try {
    for (const entry of entries) {
      if (db !== vault) break;
      if (!discard) {
        const saved = await api.changeLine(entry.scope, {...entry.body, expected_actor:props.login});
        if (active && scope.value === active && entry.scope.company_id === active.company_id &&
            entry.scope.warehouse === active.warehouse && entry.scope.delivery === active.delivery) {
          acknowledged.push(expectedSavedLine(entry.body, saved));
        }
      }
      await db.remove(entry.id);
      if (db === vault) pending.value = pending.value.filter(e => e.id !== entry.id);
    }
    finished = true;
  } catch (e) { error.value = message(e); }
  try {
    if (active && scope.value === active && acknowledged.length) {
      // Only drafts acknowledged for the currently open delivery can affect its controls.
      // This also applies if a later queued draft, or local cleanup, did not complete.
      waitingForDrafts = acknowledged;
      readbackRequired.value = true;
      await refresh();
    } else if (finished && active === scope.value && !readbackRequired.value) await refresh();
  } finally { syncing=busy.value=false; }
}
function reconnect(){online.value=true; if(pending.value.length) void syncLocal([...pending.value]);}
function disconnect(){online.value=false;}
window.addEventListener("online",reconnect);
window.addEventListener("offline",disconnect);
onBeforeUnmount(()=>{
  storeVersion++;vault=undefined;
  window.removeEventListener("online",reconnect);
  window.removeEventListener("offline",disconnect);
});
let opened=false;
watch(location, value=>{
  if(value && props.delivery && !opened) { opened=true; void open(); }
},{immediate:true});
onBeforeUnmount(close);
async function change(body: Record<string,unknown>) {
  if (!scope.value || !scopeReady.value || busy.value || readbackRequired.value) return;
  if(!navigator.onLine) {error.value=t("offlineMode");return;}
  const active = scope.value;
  busy.value = true;
  error.value = "";
  try {
    const acknowledged = await api.changeLine(active, {...body,expected_actor:props.login});
    if (active !== scope.value) return;
    waitingForDrafts = [expectedSavedLine(body, acknowledged)];
    readbackRequired.value = true;
    await refresh();
    return true;
  } catch (e) { error.value = message(e); }
  finally { busy.value = false; }
}
function fill(l: DeliveryLine) {
  if (staleEdit.value) return;
  invalidatePendingScans();
  edit.value = l;
  product.value = l.request.product_id;
  shelf.value = l.request.location_id;
  batch.value = l.request.batch_number ?? "";
  serials.value = l.request.serial_numbers?.join("\n") ?? "";
  quantityEntry.value = String(Number(l.request.quantity));
}
async function save() {
  if (!canSave.value || !chosen.value || !scope.value || quantity.value === null) return;
  const request = { product_id:product.value, location_id:shelf.value, expected_unit_code:chosen.value.unit_code,
    quantity:String(quantity.value), ...(batchRequired.value ? {batch_number:batch.value.trim()} : {}),
    ...(serialsRequired.value ? {serial_numbers:scannedSerials.value} : {}) };
  const body:Mutation={action:edit.value?"edit":"add",id:edit.value?.id,revision:edit.value?.revision,request,reference};
  let saved=false;
  if(navigator.onLine) saved=!!(await change(body));
  else {
    const db=vault;
    if(!db){storageError.value=true;return;}
    busy.value=true;
    try{
      await db.add(scope.value,body);
      const entries=await db.list();
      if(db!==vault) return;
      pending.value=entries;
      saved=true;
    }catch{storageError.value=true;}
    finally{busy.value=false;}
  }
  if(saved) {
    reference = createId();
    edit.value = undefined;
    product.value = batch.value = serials.value = "";
    quantityEntry.value = "1";
  }
}
function saveByHand() {
  if (!canSave.value) return;
  invalidatePendingScans();
  void save();
}
async function confirmMine() {
  const active = scope.value;
  const selectedLines = [...mine.value];
  if (!active || !scopeReady.value || readbackRequired.value || !selectedLines.length || product.value || edit.value || pending.value.length
    || !navigator.onLine || busy.value || props.blocked || !window.confirm(t("confirmMine")+" · "+selectedLines.length+"?")) return;
  busy.value = true;
  failures.value = {};
  let attempted = false;
  const posted: PostedWitness[] = [];
  try {
    for (const line of selectedLines) {
      if (scope.value !== active || !navigator.onLine || props.blocked) break;
      attempted = true;
      try {
        const command = { action: "confirm", id: line.id, revision: line.revision, expected_actor: props.login };
        const response = await api.changeLine(active, command);
        posted.push(expectedPostedLine(line, response));
      } catch (e) {
        if (scope.value !== active) break;
        if (!(e instanceof ApiError) || e.uncertain || e.status >= 500) {
          // A network or server error does not tell us whether the stock write committed.
          // Keep this exact line protected until a read shows the recorded receipt.
          uncertainOperationRef.value = line.request.operation_ref;
          posted.push(expectedPostedLine(line));
          break;
        }
        failures.value[line.id] = message(e);
        if ([401, 403].includes(e.status)) break;
      }
    }
    if (scope.value === active) {
      if (posted.length) {
        waitingForPosted.value = posted;
        readbackRequired.value = true;
      }
      await refresh();
    }
    if (attempted) emit("posted");
  } finally { busy.value = false; }
}
async function readBarcode(code: string) {
  const lookup = new AbortController();
  activeBarcodeLookup = lookup;
  try {
    return await api.products(props.company, code, true, lookup.signal);
  } finally {
    if (activeBarcodeLookup === lookup) activeBarcodeLookup = undefined;
  }
}
let queue = Promise.resolve();
function scan(code: string, stillActive?: () => boolean) {
  const active = scope.value;
  // Ordinary scans can queue together, but a deliberate edit replaces their draft context.
  const editRevision = manualEditRevision;
  const current = () => !!active && active === scope.value && editRevision === manualEditRevision &&
    (stillActive?.() ?? true);
  queue = queue.then(async () => {
    if (!active || !scopeReady.value || !current() || busy.value || readbackRequired.value || staleEdit.value) return;
    error.value = "";
    const local=items.value.filter(p=>p.sku===code.toUpperCase() || p.barcode===code);
    const matches = navigator.onLine ? await readBarcode(code) : {total:local.length,products:local};
    if (!current() || staleEdit.value) return;
    const shelves = props.locations.filter(l=>l.active && l.warehouse_id===active.warehouse && l.location_code===code);
    if (matches.total + shelves.length !== 1) {
      for(const hit of matches.products) if(!items.value.some(p=>p.product_id===hit.product_id)) extra.value.push(hit);
      error.value = t("retryScan"); return;
    }
    if (shelves.length) {
      if (product.value && shelf.value!==shelves[0].location_id) { error.value=t("addDelivery");return; }
      shelf.value = shelves[0].location_id; return;
    }
    const p = matches.products[0];
    if (!items.value.some(x=>x.product_id===p.product_id)) extra.value.push(p);
    if (product.value && product.value !== p.product_id) {
      if (edit.value || (!navigator.onLine && !vault)) { error.value = t("addDelivery"); return; }
      await save();
      if (product.value || !current() || readbackRequired.value) return;
    }
    if (product.value === p.product_id) {
      if (quantity.value === null || quantity.value >= maxDeliveryQuantity) {
        error.value = t("deliveryQuantityWhole");
        return;
      }
      quantityEntry.value = String(quantity.value + 1);
    } else { product.value = p.product_id; quantityEntry.value = "1"; }
    navigator.vibrate?.(40);
  }).catch(e=>{if (current()) error.value=message(e);});
}
function undoQuantity() {
  if (quantity.value !== null && quantity.value > 1) {
    invalidatePendingScans();
    quantityEntry.value = String(quantity.value - 1);
  }
}
</script>
<template>
  <details class="panel delivery" :open="!!delivery" @toggle="!($event.target as HTMLDetailsElement).open && close()">
    <summary class="font-semibold cursor-pointer">{{ t("sharedReceiving") }}</summary>
    <p v-if="error" role="alert">{{ error }}</p>
    <label>{{ t("colShelf") }}
      <select v-model="shelf" class="field" :disabled="busy" data-test="delivery-shelf" @change="changeShelf">
        <option value="">–</option><option v-for="l in locations.filter(x=>x.active && (!scope || scope.warehouse===x.warehouse_id))" :key="l.location_id" :value="l.location_id">{{ l.warehouse_name }} · {{ l.location_code }}</option>
      </select>
    </label>
    <p v-if="storageError" role="alert">{{ t("storageUnavailable") }}</p>
    <section v-if="pending.length" class="panel" data-test="queued-scans">
      <h3>{{ t("queuedScans") }} ({{ pending.length }})</h3>
      <article v-for="item in pending" :key="item.id" class="py-2 break-all">
        <p>{{ item.scope.delivery }} · {{ items.find(p=>p.product_id===item.body.request.product_id)?.sku ?? item.body.request.product_id }} × {{ item.body.request.quantity }}</p>
        <button class="action" :disabled="busy || !online || readbackRequired || unverifiedRead" @click="syncLocal([item])">{{ t("retryDraft") }}</button>
        <button class="action" :disabled="busy" @click="syncLocal([item],true)">{{ t("cancel") }}</button>
      </article>
    </section>
    <label>{{ t("deliveryId") }}<input v-model="draft" class="field code" :readonly="!!scope" data-test="delivery-code"/></label>
    <div class="flex flex-wrap gap-2">
      <button v-if="!scope" class="action" :disabled="busy || !location" @click="draft=createId();open()">{{ t("newDelivery") }}</button>
      <button v-if="!scope" class="action" :disabled="busy || !location || !draft" @click="open" data-test="delivery-open">{{ t("openDelivery") }}</button>
      <button v-else class="action" :disabled="busy" @click="close">{{ t("cancel") }}</button>
    </div>
    <p v-if="scope && readBusy" role="status">{{ t("loading") }}</p>
    <div v-if="scope && firstReadError" role="alert">
      {{ firstReadError }}
      <button type="button" class="action" data-test="delivery-read-retry" @click="refresh">{{ t("retry") }}</button>
    </div>
    <div v-if="scope && readbackRequired && !readBusy" role="status" data-test="delivery-saved-readback">
      {{ t(uncertainOperationRef ? "deliveryUncertainReadback" :
        waitingForPosted.length ? "deliveryPostedReadback" : "deliverySavedReadback") }}
      <p v-if="uncertainOperationRef" class="text-sm">
        {{ t("pendingOperationReference") }}
        <bdi class="code break-all select-text" dir="ltr" data-test="delivery-uncertain-reference">{{ uncertainOperationRef }}</bdi>
      </p>
      <button type="button" class="action" :disabled="!online || busy" data-test="delivery-saved-read-retry" @click="refresh">{{ t("retry") }}</button>
    </div>
    <template v-if="scope && scopeReady">
      <details v-if="supervisor" class="border rounded p-2 mt-2" data-test="delivery-supervisor-check">
        <summary class="cursor-pointer">{{ t("deliverySupervisorCheck") }}</summary>
        <form class="flex flex-wrap gap-2 items-end mt-2" @submit.prevent="checkSupervisorReceipt">
          <label class="grow min-w-0">
            {{ t("deliverySupervisorOperation") }}
            <input v-model="supervisorReference" class="field code w-full" dir="ltr" maxlength="48" autocomplete="off"
              :disabled="!supervisorCheckAvailable" data-test="delivery-supervisor-reference"/>
          </label>
          <button type="submit" class="action" :disabled="!supervisorCheckAvailable || !validSupervisorReference || supervisorCheckBusy"
            data-test="delivery-supervisor-submit">{{ t("deliverySupervisorFind") }}</button>
        </form>
        <p v-if="supervisorCheckBusy" role="status">{{ t("loading") }}</p>
        <p v-else-if="supervisorCheck === 'unresolved'" role="status" data-test="delivery-supervisor-unresolved">
          {{ t("deliverySupervisorUnresolved") }}
        </p>
        <div v-else-if="supervisorReceipt" role="status" class="space-y-1 mt-2" data-test="delivery-supervisor-result">
          <p class="font-semibold">{{ t("deliverySupervisorVerified") }}</p>
          <p>
            {{ t("receiptRef") }}:
            <bdi class="code break-all select-text" dir="ltr" data-test="delivery-supervisor-movement">{{ supervisorReceipt.movement_id }}</bdi>
          </p>
          <p>
            <bdi>{{ items.find(item => item.product_id === supervisorReceipt?.product_id)?.sku ?? supervisorReceipt.product_id }}</bdi>
            × {{ supervisorReceipt.quantity }} ·
            {{ locations.find(shelf => shelf.location_id === supervisorReceipt?.location_id)?.location_code ?? supervisorReceipt.location_id }}
          </p>
        </div>
      </details>
      <p aria-live="polite">{{ t("quantity") }} · {{ lines.reduce((n,l)=>n+Number(l.request.quantity),0) }} · {{ login }} × {{ mine.reduce((n,l)=>n+Number(l.request.quantity),0) }}</p>
      <Scanner v-if="!readbackRequired && !staleEdit" @scan="scan"/>
      <p v-if="staleEdit" role="alert" data-test="delivery-stale-edit">{{ t("deliveryStaleEdit") }}</p>
      <div class="flex gap-2 flex-wrap">
        <button v-if="product || edit" class="action" @click="cancelEdit" :disabled="busy" data-test="delivery-cancel-edit">{{ t("cancel") }}</button>
      </div>
      <form @submit.prevent="saveByHand" class="space-y-3">
        <ActiveSkuPicker v-model="editableProduct" :company-id="company" :products="items"
          search-test="shared-delivery" select-test="delivery-product" input-class="field" button-class="action"
          required :disabled="busy || readbackRequired" />
        <label>{{ t("quantity") }}<input v-model="quantityEntry" type="text" inputmode="numeric" maxlength="16" autocomplete="off"
          required class="field" :disabled="busy || readbackRequired" :aria-invalid="!!quantityEntry && quantity === null"
          :aria-describedby="quantityEntry && quantity === null ? 'delivery-quantity-guide' : undefined" data-test="delivery-quantity" @input="invalidatePendingScans"/></label>
        <p v-if="quantityEntry && quantity === null" id="delivery-quantity-guide" role="alert">{{ t("deliveryQuantityWhole") }}</p>
        <label v-if="batchRequired">{{ t("trackingBatchNumber") }}<input v-model="batch" class="field" required :disabled="busy || readbackRequired" data-test="delivery-batch" @input="invalidatePendingScans"/></label>
        <SerialInput v-if="serialsRequired" v-model="serials" :quantity="quantity ?? 0" :invalid="!!serials && invalidSerials" test="delivery-serials" :disabled="busy || readbackRequired" @update:model-value="invalidatePendingScans" />
        <p v-if="serialsRequired" id="delivery-serial-guide" class="text-sm">{{ t("deliverySerialGuide") }}</p>
        <button class="action" type="button" :disabled="quantity === null || quantity <= 1 || busy || readbackRequired" @click="undoQuantity">{{ t("undoScan") }}</button>
        <button class="action primary" :disabled="!canSave" data-test="delivery-save">{{ t(edit?'save':'addDelivery') }}</button>
      </form>
      <article v-for="l in lines" :key="l.id" class="border-t py-3">
        <b>{{ items.find(p=>p.product_id===l.request.product_id)?.sku ?? l.request.product_id }} × {{ l.request.quantity }}</b>
        · {{ locations.find(s=>s.location_id===l.request.location_id)?.location_code }} · {{ l.assignee }}
        <span class="stage">{{ t(l.result?'postedLine':'waitingLine') }}</span>
        <p v-if="postedMovement(l)" class="text-sm">
          {{ t("receiptRef") }}: <bdi class="code break-all" dir="ltr" data-test="delivery-receipt-reference">{{ postedMovement(l) }}</bdi>
        </p>
        <p v-if="failures[l.id]" role="alert">{{ failures[l.id] }}</p>
        <div v-if="!l.result" class="flex gap-2">
          <button v-if="l.assignee === login" class="action" :disabled="busy || readbackRequired || staleEdit" @click="fill(l)">{{ t('edit') }}</button>
          <button v-if="l.assignee === login || supervisor" class="action" :disabled="busy || readbackRequired || staleEdit" @click="transfer=l;target=reason=''">{{ t("handOver") }}</button>
        </div>
        <details v-if="l.history.length"><summary>{{ t("reportAudit") }}</summary>
          <p v-for="h in l.history" :key="h.time">{{ h.time }} · {{ h.actor }} → {{ h.target }} · {{ h.reason }}</p>
        </details>
      </article>
      <form v-if="transfer" class="space-y-3" @submit.prevent="change({action:'transfer',id:transfer.id,revision:transfer.revision,target,reason}).then(ok=>{if(ok) transfer=undefined})">
        <label>{{ t("memberUser") }}<input class="field" v-model.trim="target" required/></label>
        <label>{{ t("handReason") }}<input class="field" v-model.trim="reason" required/></label>
        <button class="action" :disabled="busy || readbackRequired || staleEdit">{{ t("handOver") }}</button>
      </form>
      <button class="action primary" :disabled="busy || !online || blocked || readbackRequired || pending.length>0 || !mine.length || !!product || !!edit" data-test="delivery-confirm-mine" @click="confirmMine">{{ t("confirmMine") }} ({{ mine.length }})</button>
    </template>
  </details>
</template>
