<script setup lang="ts">
import CustomerPayment from "./CustomerPayment.vue";
import PaymentSummary from "./PaymentSummary.vue";
import WhatsAppShare from "./WhatsAppShare.vue";
import { orderSummary } from "./whatsapp";
import ActionDropdown from "./ActionDropdown.vue";
import Pager from "./Pager.vue";
import { wholeUnitQuantity } from "./unit-quantity";
import { chosenShipmentQuantities, shipmentLimit, shipmentUnitQuantity, type ShipmentQuantityChoice } from "./shipment-quantity";
import { chosenReturnQuantities, returnLotQuantity, type ReturnChoice } from "./return-quantity";
import { readReturnAttempt, returnAttemptKey, type ReturnAttempt } from "./return-receipt-attempt";
import { matchesReturnInspectionAcknowledgement, readReturnInspection, restoreInspectionScope, returnInspectionKey, type RecordedInspection, type ReturnInspectionScope } from "./return-inspection-readback";
import { importDraftFingerprint, importHoldKey, readImportHold, storeImportHold } from "./import-hold-marker";
import { cancellationHoldKey, clearCancellationHold, readCancellationHolds, readOrderCancellation, rememberCancellationHold, type CancellationTarget, type RecordedCancellation } from "./cancel-order-readback";
import { readOrderConfirmation } from "./confirm-order-readback";
import { useListing } from "./useListing";
import PCBuilder from "./PCBuilder.vue";
import { orderLabel, publicReference } from "./displayCode";
import QuickOrder from "./QuickOrder.vue";
import Quotes from "./Quotes.vue";
import { formatRoute } from "./route";
import SectionLinks from "./SectionLinks.vue";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type BillingDetails, type ImportResult, type ImportReview, type Invoice, type Order, type OrderShipment, type PickLine, type PortalReturn, type ReturnLine, type ReturnOption, type ShipmentReturn } from "./api";
import CarrierLabel from "./CarrierLabel.vue";
import AssemblyInspectionStatus from "./AssemblyInspectionStatus.vue";
import AssignedPickHandoff from "./AssignedPickHandoff.vue";
import OrderFulfillmentPreview from "./OrderFulfillmentPreview.vue";
import BuildExceptions from "./BuildExceptions.vue";
import SerialLookup from "./SerialLookup.vue";
import orderImportTemplate from "./order-import-template.csv?raw";
import { displayDate, locale, numberFormat, t } from "./i18n";

const props = defineProps<{ companyId: string; initial?:string; status?:string; userLogin: string; billingRequired?: boolean; initialInvoice?: string; initialOrderReference?: string; initialOrderId?: string; assignedReferenceIssuance?: boolean; printingAllowed?: boolean; fulfillmentPreviewEnabled?: boolean; caps?: string[] }>();
const emit = defineEmits<{ "session-changed": [error: ApiError] }>();
const entry = ref("ordersTitle");
const lookupOpened = ref(false);
const tabs = computed(() => ["ordersTitle", "newDirect",
  ...(props.caps?.some(cap => cap === "configure_pc" || cap === "assemble_pc") ? ["pcTitle"] : []),
  "navQuotes", "sellerFiles"]);
const visited = ref(new Set<string>());
const saved = ref<{ message: string; code?: string | null }>();
function selectTab(tab: string) {
  visited.value.add(tab);
  entry.value = tab;
  saved.value = undefined;
}
async function orderSaved(code?: string | null, message = t("quoteConverted")) {
  selectTab("ordersTitle");
  saved.value = { message, code };
  orderQuery.value = selectedOrderStatus.value = "";
  await retryLoad(1, "", "");
  orderHeading.value?.focus();
}
const orders = ref<Order[]>([]);
const pinnedOrder = computed(() => props.initialOrderId?.trim().toLowerCase() ?? "");
const inspectionTarget = ref("");
const fulfillmentPreviewOrder = ref("");
const fulfillmentPreviewRevision = ref(0);
function discardFulfillmentPreview() {
  if (!fulfillmentPreviewOrder.value) return;
  fulfillmentPreviewOrder.value = "";
  fulfillmentPreviewRevision.value++;
}
function discardHiddenFulfillmentPreview() {
  if (document.visibilityState === "hidden") discardFulfillmentPreview();
}

function showFulfillmentPreview(order: Order) {
  return props.fulfillmentPreviewEnabled === true && !!order.sales_order &&
    !order.work_order && !order.delivery_return &&
    ["confirmed", "picking", "picked", "partially_dispatched", "dispatched"].includes(order.status);
}

const orderHeading = ref<HTMLElement>();
const orderFilters = ref<HTMLFormElement>();
const orderPage = ref(1);
const ordersTotal = ref(0);
const orderPageSize = ref(100);
const lastOrderPage = computed(() => Math.max(1, Math.ceil(ordersTotal.value / orderPageSize.value)));
const orderRange = computed(() => {
  if (!orders.value.length) return "";
  const offset = (orderPage.value - 1) * orderPageSize.value;
  const format = (value: number) => numberFormat.value.format(value);
  return t(orders.value.length === 1 ? "ordersSingleRange" : "ordersRange", {
    first: format(offset + 1),
    last: format(offset + orders.value.length),
    total: format(ordersTotal.value),
  });
});
let requestedOrderPage = 1;
const orderQuery = ref(publicReference(props.initialOrderReference ?? props.initial));
const selectedOrderStatus = ref("");
const appliedOrderQuery = ref("");
const appliedOrderStatus = ref("");
let requestedOrderQuery = "";
let requestedOrderStatus = "";
const error = ref<ApiError | null>(null);
const dispatchInspectionOrder = ref("");
const isDispatchInspectionError = (failure: unknown) => failure instanceof ApiError &&
  (failure.code === "assembly_dispatch_inspection" || failure.code === "assembly_dispatch_serial");
const inlineDispatchInspectionOrder = computed(() => isDispatchInspectionError(error.value) ? dispatchInspectionOrder.value : "");
const showDispatchInspectionInline = computed(() => orders.value.some(
  (order) => order.order_id === inlineDispatchInspectionOrder.value && order.work_order,
));
const refreshError = ref<ApiError | null>(null);
const busy = ref(false);
const actionsBlocked = computed(() => busy.value || !!refreshError.value);
const loaded = ref(false);
const seller = ref("");
const marketplace = ref("");
const fileText = ref("");
const fileReading = ref(false);
const fileReadError = ref<"importFileTooLarge" | "importFileUnreadable" | null>(null);
const importBlocked = computed(() => actionsBlocked.value || fileReading.value || !!fileReadError.value || !fileText.value.trim());
const MAX_IMPORT_BYTES = 1_000_000; // Same preflight limit as the order parser.
let fileReadRevision = 0;
const result = ref<ImportResult | null>(null);
const importStorageIssue = ref(false);
const importFingerprintMismatch = ref(false);
const importKey = importHoldKey(props.companyId, props.userLogin);
let restoredImport: string | null = null;
try { restoredImport = readImportHold(sessionStorage, importKey); }
catch { importStorageIssue.value = true; }
const holdFingerprint = ref(restoredImport);
const importUnconfirmed = ref(!!restoredImport);
const importDraftReselect = ref(!!restoredImport);
const importNeedsReconciliation = ref(false);
const importAlreadyPresent = ref(false);
const importDraftLocked = computed(() => actionsBlocked.value || (importUnconfirmed.value && !importDraftReselect.value));
function releaseImportHold() {
  try {
    // Clean up only the marker we recorded or restored for this view.
    if (readImportHold(sessionStorage, importKey) !== holdFingerprint.value) throw new Error("Seller import hold changed.");
    sessionStorage.removeItem(importKey);
    holdFingerprint.value = null;
    importStorageIssue.value = false;
    return true;
  } catch {
    importStorageIssue.value = true;
    return false;
  }
}
const importFieldErrors = ref<Partial<Record<"seller_account" | "marketplace" | "file_text", string>>>({});
// A reply describes one set of inputs only; clear synchronously before setting a save result.
watch([seller, marketplace, fileText], ([name, market, text], [oldName, oldMarket, oldText]) => {
  result.value = null;
  importAlreadyPresent.value = false;
  importFingerprintMismatch.value = false;
  if (name !== oldName) delete importFieldErrors.value.seller_account;
  if (market !== oldMarket) delete importFieldErrors.value.marketplace;
  if (text !== oldText) delete importFieldErrors.value.file_text;
  if (error.value?.code === "import_empty_rows") error.value = null;
}, { flush: "sync" });
const reviews = ref<ImportReview[]>([]);
const reviewPage = ref(1);
const reviewLastPage = ref(1);
let requestedReviewPage = 1;
const reviewsLoading = ref(false);
const reviewsFailed = ref(false);
let reviewRevision = 0;
const picklist = ref<{ order_id: string; lines: PickLine[]; picked: PickLine[] } | null>(null);
const loadingPickOrder = ref("");
let pickListRevision = 0;
let printRevision = 0;
watch([() => props.companyId, () => props.userLogin, () => props.printingAllowed, locale],
  () => { ++printRevision; }, { flush: "sync" });
onBeforeUnmount(() => { ++pickListRevision; ++reviewRevision; ++fileReadRevision; ++printRevision; ++inspectionRecoveryRevision; ++cancellationReadRevision; ++confirmationReadRevision; });
const collect = ref<Record<string, string>>({});
const collectSerials = ref<Record<string, string>>({});
const lineKey = (line: PickLine) => line.reservation_id ?? (line.location_id + ":" + line.sku);
const scans = (line: PickLine) => (collectSerials.value[lineKey(line)] ?? "").split(/[\r\n,]+/).map((serial) => serial.trim()).filter(Boolean);
function collectedQuantity(line: PickLine): number {
  if (line.requires_serials) return scans(line).length;
  return wholeUnitQuantity(collect.value[lineKey(line)] ?? "") ?? NaN;
}
const serialFormat = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
function invalidCollected(line: PickLine): boolean {
  const quantity = collectedQuantity(line);
  if (!Number.isInteger(quantity) || quantity < 0 || quantity > line.quantity) return true;
  if (!line.requires_serials) return false;
  const serials = scans(line);
  return serials.length > 1000 || serials.some(value => !serialFormat.test(value)) ||
    new Set(serials.map(value => value.toLowerCase())).size !== serials.length;
}
const hasCollected = computed(() => (picklist.value?.lines ?? []).some(line => collectedQuantity(line) > 0));
const canConfirmCollected = computed(() => hasCollected.value && !(picklist.value?.lines ?? []).some(invalidCollected));
const returnShelves = ref<Awaited<ReturnType<typeof api.returnLocations>>["locations"] | null>(null);
const selectedReturnShelf = ref<Record<string, string>>({});
const carrierTarget = ref("");
const portalReturns = ref<{ orderId: string; rows: PortalReturn[] } | null>(null);

const input = "field";
const button = "action";
const card = "panel";
const STATUS: Record<string, string> = { imported: "statusImported", assembling: "statusAssembling", confirmed: "statusConfirmed", shortage: "statusShortage", picking: "statusPicking", picked: "statusPicked", return_pending: "statusReturnPending", partially_dispatched: "statusPartiallyDispatched", dispatched: "statusDispatched", return_inspection: "statusReturnInspection", partially_returned: "statusPartiallyReturned", returned: "statusReturned", cancelled: "statusCancelled" };
const MARK: Record<string, string> = { imported: "• ", assembling: "… ", confirmed: "✓ ", shortage: "! ", picking: "! ", picked: "✓ ", return_pending: "! ", dispatched: "✓ ", returned: "– ", cancelled: "– " };
const REASON: Record<string, string> = { malformed: "reasonMalformed", unmapped_sku: "reasonUnmappedSku", archived_sku: "reasonArchivedSku", over_limit: "reasonOverLimit", marketplace_review: "reasonMarketplaceReview", changed_order: "reasonChangedOrder" };

async function load(page = orderPage.value, query = appliedOrderQuery.value, status = appliedOrderStatus.value) {
  fulfillmentPreviewRevision.value++;
  fulfillmentPreviewOrder.value = "";
  requestedOrderPage = page;
  requestedOrderQuery = query;
  requestedOrderStatus = status;
  try {
    const id = pinnedOrder.value;
    const listing = id ? api.orderById(props.companyId, id) : (status === "waiting" || /^SO-/i.test(query) || (props.initial && query === props.initial && !props.initialOrderReference))
      ? api.orders(props.companyId, page, "", "", query, status) : status ? api.orders(props.companyId, page, query, status) :
      query ? api.orders(props.companyId, page, query) : api.orders(props.companyId, page);
    const list = await listing;
    if (id && (!Array.isArray(list?.orders) || list.total !== list.orders.length || list.orders.length > 1 ||
      list.orders.some(row => row.order_id !== id))) {
      throw new ApiError("server", 502, "The requested order could not be verified.");
    }
    const size = list.page_size ?? 100;
    const lastPage = Math.max(1, Math.ceil(list.total / size));
    if (page > lastPage && !list.orders.length) {
      await load(lastPage, query, status);
      return;
    }
    if (list.orders.some((order) => order.status === "return_inspection" || order.shipments?.some((shipment) => shipment.status === "return_inspection")) && returnShelves.value === null) {
      returnShelves.value = (await api.returnLocations(props.companyId)).locations;
    }
    const nextPage = list.page ?? page;
    const viewChanged = nextPage !== orderPage.value || query !== appliedOrderQuery.value || status !== appliedOrderStatus.value;
    const openingLinkedOrder = !!id && !loaded.value && list.orders.length === 1;
    if (viewChanged) closeOrderPanels();
    appliedOrderQuery.value = query;
    appliedOrderStatus.value = status;
    orderPage.value = nextPage;
    orderPageSize.value = size;
    ordersTotal.value = list.total;
    orders.value = list.orders;
    refreshError.value = null;
    loaded.value = true;
    if (viewChanged || openingLinkedOrder) {
      await nextTick();
      const heading = orderHeading.value;
      if (!openingLinkedOrder || document.activeElement === document.body ||
        heading?.closest('[data-test="orders"]')?.contains(document.activeElement)) heading?.focus();
    }
  } catch (e) {
    refreshError.value = e as ApiError;
  }
}

async function retryLoad(page = requestedOrderPage, query = requestedOrderQuery, status = requestedOrderStatus) {
  if (busy.value) return;
  busy.value = true;
  try {
    await load(page, query, status);
  } finally {
    busy.value = false;
  }
}

function searchOrders(clear = false) {
  if (actionsBlocked.value) return;
  if (clear) orderQuery.value = "";
  return retryLoad(1, orderQuery.value.trim(), appliedOrderStatus.value);
}

function filterOrderStatus(event: Event) {
  if (actionsBlocked.value) return;
  selectedOrderStatus.value = (event.target as HTMLSelectElement).value;
  return retryLoad(1, appliedOrderQuery.value, selectedOrderStatus.value);
}

const READ_ONLY_ORDER_ACTION = Symbol("read-only order action");
async function run(action: () => Promise<unknown>, refreshAfterImport?: () => boolean) {
  if (actionsBlocked.value) return;
  busy.value = true;
  error.value = null;
  dispatchInspectionOrder.value = "";
  try {
    try {
      if (await action() === READ_ONLY_ORDER_ACTION) return;
    } catch (e) {
      error.value = e as ApiError;
    }
    // A write can leave the old order state visible until the refresh settles.
    if (refreshAfterImport?.()) {
      orderQuery.value = "";
      selectedOrderStatus.value = "";
      await load(1, "", "");
    } else {
      await load();
    }
  } finally {
    busy.value = false;
  }
}

async function loadReviews(page = requestedReviewPage) {
  requestedReviewPage = page;
  const revision = ++reviewRevision;
  reviewsLoading.value = true;
  try {
    const reply = await api.importReviews(props.companyId, page);
    if (revision !== reviewRevision) return;
    const lastPage = Math.max(1, Math.ceil((reply.total ?? reply.reviews.length) / (reply.page_size ?? 100)));
    if (page > lastPage && !reply.reviews.length) {
      await loadReviews(lastPage);
      return;
    }
    reviewPage.value = reply.page ?? page;
    reviewLastPage.value = lastPage;
    reviews.value = reply.reviews;
    reviewsFailed.value = false;
  } catch {
    if (revision !== reviewRevision) return;
    // Failed reads must not leave actionable review entries on screen.
    reviews.value = [];
    reviewsFailed.value = true;
  } finally {
    if (revision === reviewRevision) reviewsLoading.value = false;
  }
}

function downloadImportTemplate() {
  const csv = "\uFEFF" + orderImportTemplate.replace(/\r?\n/g, "\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "smartstock-order-template.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const selectedFile = ref("");
function resetFileRead() {
  selectedFile.value = "";
  ++fileReadRevision;
  fileReading.value = false;
  fileReadError.value = null;
  delete importFieldErrors.value.file_text;
}

async function openImportFile(event: Event) {
  const picker = event.target as HTMLInputElement;
  const file = picker.files?.[0];
  picker.value = "";
  if (!file || importDraftLocked.value) return;
  resetFileRead();
  selectedFile.value = file.name;
  const revision = fileReadRevision;
  result.value = null;
  if (file.size > MAX_IMPORT_BYTES) {
    fileReadError.value = "importFileTooLarge";
    return;
  }
  fileReading.value = true;
  try {
    const bytes = await file.arrayBuffer();
    if (revision !== fileReadRevision) return;
    fileText.value = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    if (revision !== fileReadRevision) return;
    fileReadError.value = "importFileUnreadable";
  } finally {
    if (revision === fileReadRevision) fileReading.value = false;
  }
}

function send(dry: boolean) {
  if (importBlocked.value || (!dry && (importUnconfirmed.value || importStorageIssue.value || holdFingerprint.value))) return;
  const draft = { company_id: props.companyId, seller_account: seller.value.trim(), marketplace: marketplace.value.trim(), file_text: fileText.value };
  result.value = null;
  importFieldErrors.value = {};
  let createdOrders = false;
  return run(async () => {
    importFingerprintMismatch.value = false;
    if (!dry || importUnconfirmed.value) {
      let fingerprint: string;
      try { fingerprint = await importDraftFingerprint(draft, crypto.subtle); }
      catch { importStorageIssue.value = true; return READ_ONLY_ORDER_ACTION; }
      if (dry) {
        if (!holdFingerprint.value || fingerprint !== holdFingerprint.value) {
          importFingerprintMismatch.value = true;
          return READ_ONLY_ORDER_ACTION;
        }
        importDraftReselect.value = false;
      } else {
        try {
          if (readImportHold(sessionStorage, importKey) !== null) throw new Error("Another seller import is held.");
          storeImportHold(sessionStorage, importKey, fingerprint);
          holdFingerprint.value = fingerprint;
        } catch { importStorageIssue.value = true; return READ_ONLY_ORDER_ACTION; }
      }
    }
    try {
      const response = await api.importOrders({ ...draft, dry_run: dry ? "1" : "0" });
      if (!response || response.dry_run !== dry || !Array.isArray(response.problems)) {
        throw new ApiError("server", 502, "Missing seller import acknowledgement.");
      }
      if (!dry) {
        selectedFile.value = "";
        releaseImportHold();
        fileText.value = "";
        createdOrders = response.orders_new > 0;
      } else if (importUnconfirmed.value) {
        // The preview can observe identical orders already present, but cannot attribute a past write.
        const allPresent = response.dry_run === true && response.orders_new === 0 && response.orders_review === 0
          && Number.isSafeInteger(response.orders_duplicate) && response.orders_duplicate > 0
          && response.problems.length === 0 && (response.problems_total ?? 0) === 0;
        importNeedsReconciliation.value = !allPresent;
        if (allPresent && releaseImportHold()) {
          fileText.value = "";
          importUnconfirmed.value = false;
          importDraftReselect.value = false;
          importAlreadyPresent.value = true;
        }
      }
      result.value = response;
    } catch (problem) {
      // A structured gateway error can arrive after the order import committed.
      if (!dry && (problem instanceof TypeError ||
          (problem instanceof ApiError && (problem.uncertain || problem.status >= 500)))) {
        importUnconfirmed.value = true;
        importNeedsReconciliation.value = false;
        return;
      }
      if (!dry) releaseImportHold();
      if (!(problem instanceof ApiError) || problem.code !== "validation_error" || !problem.fields) throw problem;
      const { seller_account, marketplace: market, file_text } = problem.fields;
      if (!seller_account && !market && !file_text) throw problem;
      importFieldErrors.value = {
        ...(seller_account ? { seller_account: seller_account } : {}),
        ...(market ? { marketplace: market } : {}),
        ...(file_text ? { file_text } : {}),
      };
    } finally {
      if (!dry) void loadReviews(1);
    }
  }, () => createdOrders);
}
function resolveReview(r: ImportReview) {
  if (reviewsLoading.value || reviewsFailed.value) return;
  return run(async () => {
    try {
      await api.resolveReview({ company_id: props.companyId, review_id: r.review_id });
    } finally {
      void loadReviews();
    }
  });
}
async function runOrderRead(action: () => Promise<void>, blocked = actionsBlocked.value) {
  if (blocked) return;
  busy.value = true;
  error.value = null;
  try {
    await action();
  } catch (failure) {
    error.value = failure as ApiError;
  } finally {
    // A lookup or a panel toggle has not changed the order list.
    busy.value = false;
  }
}
async function loadPortalReturns(order: Order) {
  const { returns } = await api.portalStaffReturns(props.companyId, order.order_id);
  portalReturns.value = { orderId: order.order_id, rows: returns };
}
const showPortalReturns = (order: Order) => runOrderRead(async () => {
  if (portalReturns.value?.orderId === order.order_id) portalReturns.value = null;
  else await loadPortalReturns(order);
});
const decidePortalReturn = (order: Order, entry: PortalReturn, status: "authorized" | "rejected") => run(async () => {
  await api.decidePortalReturn({ company_id: props.companyId, order_id: order.order_id, request_id: entry.name, status });
  await loadPortalReturns(order);
});
const invoicePanel = ref<{ order_id: string; shipmentId?: string; data: Invoice } | null>(null);
const paymentOrder = ref<Order>();
function paymentSaved() {
  const id = paymentOrder.value?.order_id;
  paymentOrder.value = undefined;
  void run(async () => {
    const panel = invoicePanel.value;
    if (panel && panel.order_id === id) {
      invoicePanel.value = null;
      invoicePanel.value = { ...panel, data: await api.getInvoice(props.companyId, panel.order_id, panel.shipmentId) };
    }
  });
}
const billingReview = ref<{ orderId: string; shipment?: OrderShipment; details: BillingDetails } | null>(null);
type InvoiceMarker = { orderId: string; shipmentId?: string };
type InvoiceIssueScope = InvoiceMarker & { orderLabel?: string; deliveryNote?: string };
const invoiceIssueKey = "smartstock:pending-sales-invoice:" + JSON.stringify([props.companyId, props.userLogin]);
const invoiceIssueStorage = ref<"blocked" | "cleanup" | null>(null);
const invoiceMarkerId = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const pendingInvoiceIssue = ref<InvoiceIssueScope | null>(null);
const invoiceNotYetFound = ref<InvoiceIssueScope | null>(null);
const recoveredInvoiceNumber = ref("");
const sameInvoiceScope = (a: InvoiceMarker, b: InvoiceMarker) =>
  a.orderId === b.orderId && a.shipmentId === b.shipmentId;

function readInvoiceMarker(): InvoiceMarker | null {
  const raw = sessionStorage.getItem(invoiceIssueKey);
  if (raw === null) return null;
  const item = JSON.parse(raw) as InvoiceMarker;
  if (!item || typeof item !== "object" || Object.keys(item).some(key => key !== "orderId" && key !== "shipmentId")
    || typeof item.orderId !== "string" || !invoiceMarkerId.test(item.orderId)
    || (item.shipmentId !== undefined && (typeof item.shipmentId !== "string" || !invoiceMarkerId.test(item.shipmentId)))) {
    throw new Error("Invalid invoice verification reference.");
  }
  return { orderId: item.orderId, shipmentId: item.shipmentId };
}
try { pendingInvoiceIssue.value = readInvoiceMarker(); }
catch { invoiceIssueStorage.value = "blocked"; }

function releaseInvoiceMarker(scope: InvoiceMarker) {
  try {
    const saved = readInvoiceMarker();
    if (saved && !sameInvoiceScope(saved, scope)) throw new Error("Invoice verification reference changed.");
    if (saved) sessionStorage.removeItem(invoiceIssueKey);
    pendingInvoiceIssue.value = null;
    invoiceIssueStorage.value = null;
  } catch { invoiceIssueStorage.value = "cleanup"; }
}
const invoiceReferenceLabel = (scope: InvoiceIssueScope) => {
  const order = orders.value.find(row => row.order_id === scope.orderId);
  return scope.deliveryNote || order?.shipments?.find(row => row.shipment_id === scope.shipmentId)?.delivery_note
    || scope.orderLabel || order?.external_order_id || "";
};
function exactInvoice(data: Invoice, scope: InvoiceIssueScope): Invoice {
  if (data?.order_id !== scope.orderId || (data.shipment_id ?? undefined) !== scope.shipmentId || !data.invoice?.trim()
    || !data.delivery_note?.trim() || (scope.deliveryNote && data.delivery_note !== scope.deliveryNote)
    || !data.synchronization || !Array.isArray(data.lines)) {
    throw new ApiError("server", 502, "Missing or mismatched invoice acknowledgement.");
  }
  return data;
}
function recordIssuedInvoice(scope: InvoiceIssueScope, data: Invoice) {
  invoicePanel.value = { order_id: scope.orderId, shipmentId: scope.shipmentId, data };
  if (billingReview.value?.orderId === scope.orderId &&
    billingReview.value.shipment?.shipment_id === scope.shipmentId) billingReview.value = null;
}
const issueInvoice = (o: Order, billing?: BillingDetails, shipment?: OrderShipment) =>
  run(async () => {
    if (pendingInvoiceIssue.value) return READ_ONLY_ORDER_ACTION;
    invoiceNotYetFound.value = null;
    recoveredInvoiceNumber.value = "";
    const scope: InvoiceIssueScope = {
      orderId: o.order_id, orderLabel: o.external_order_id, shipmentId: shipment?.shipment_id, deliveryNote: shipment?.delivery_note,
    };
    try {
      const existing = readInvoiceMarker();
      if (existing) {
        pendingInvoiceIssue.value = existing;
        invoiceIssueStorage.value = null;
        return READ_ONLY_ORDER_ACTION;
      }
      if (!invoiceMarkerId.test(scope.orderId) || (scope.shipmentId && !invoiceMarkerId.test(scope.shipmentId))) {
        throw new Error("Invalid invoice verification scope.");
      }
      // Record only opaque IDs before the POST. Do not persist the billing form, names, or amounts.
      sessionStorage.setItem(invoiceIssueKey, JSON.stringify({ orderId: scope.orderId, shipmentId: scope.shipmentId }));
      pendingInvoiceIssue.value = scope;
      invoiceIssueStorage.value = null;
    } catch {
      invoiceIssueStorage.value = "blocked";
      return READ_ONLY_ORDER_ACTION;
    }
    try {
      const data = await api.issueInvoice({ company_id: props.companyId, order_id: scope.orderId,
        operation_reference: crypto.randomUUID(), billing, shipment_id: scope.shipmentId });
      recordIssuedInvoice(scope, exactInvoice(data, scope));
      releaseInvoiceMarker(scope);
    } catch (e) {
      // A gateway or server error may arrive after the invoice was recorded.
      if (e instanceof ApiError && !e.uncertain && e.status < 500) {
        releaseInvoiceMarker(scope);
        throw e;
      }
      return READ_ONLY_ORDER_ACTION;
    }
  });
const invoiceChoice = ref("");
const billableShipments = (order: Order) => (order.shipments ?? []).filter(
  shipment => !shipment.sales_invoice && shipment.status === "dispatched",
);
function chooseInvoice(order: Order) {
  const shipments = billableShipments(order);
  if (shipments.length === 1) beginInvoice(order, shipments[0]);
  else invoiceChoice.value = invoiceChoice.value === order.order_id ? "" : order.order_id;
}
const checkIssuedInvoice = () => run(async () => {
  const scope = pendingInvoiceIssue.value;
  if (!scope) return READ_ONLY_ORDER_ACTION;
  if (invoiceIssueStorage.value === "cleanup") {
    releaseInvoiceMarker(scope);
    return READ_ONLY_ORDER_ACTION;
  }
  try {
    const data = exactInvoice(await api.getInvoice(props.companyId, scope.orderId, scope.shipmentId), scope);
    recordIssuedInvoice(scope, data);
    recoveredInvoiceNumber.value = data.invoice;
    releaseInvoiceMarker(scope);
  } catch (e) {
    if (!(e instanceof ApiError) || e.code !== "invoice_not_found" || e.status !== 404) throw e;
    invoiceNotYetFound.value = scope;
    releaseInvoiceMarker(scope);
  }
});
function beginInvoice(order: Order, shipment?: OrderShipment) {
  invoiceChoice.value = "";
  if (actionsBlocked.value || pendingInvoiceIssue.value) return;
  if (!props.billingRequired) return issueInvoice(order, undefined, shipment);
  if (billingReview.value?.orderId === order.order_id &&
    billingReview.value.shipment?.shipment_id === shipment?.shipment_id) return;
  billingReview.value = { orderId: order.order_id, shipment, details: { country: "", buyer_type: "b2c", name: "" } };
}
function confirmInvoice(order: Order, billing: BillingDetails) {
  if (pendingInvoiceIssue.value) return;
  void issueInvoice(order, billing.buyer_type === "b2c" ? { country: billing.country, buyer_type: "b2c", name: billing.name } : billing, billingReview.value?.shipment);
}
const showInvoice = (o: Order, shipmentId?: string) =>
  run(async () => {
    if (invoicePanel.value?.order_id === o.order_id && invoicePanel.value.shipmentId === shipmentId) {
      invoicePanel.value = null;
      return READ_ONLY_ORDER_ACTION;
    }
    const shipment = shipmentId ? o.shipments?.find(row => row.shipment_id === shipmentId) : undefined;
    const expectedInvoice = shipmentId ? shipment?.sales_invoice : o.sales_invoice;
    const data = exactInvoice(await api.getInvoice(props.companyId, o.order_id, shipmentId), {
      orderId: o.order_id, shipmentId, deliveryNote: shipment?.delivery_note,
    });
    if (expectedInvoice && data.invoice !== expectedInvoice) {
      throw new ApiError("server", 502, "The reply identifies a different invoice.");
    }
    invoicePanel.value = { order_id: o.order_id, shipmentId, data };
    return READ_ONLY_ORDER_ACTION;
  });
const earlier = ref<"" | "posted" | "not_posted">("");
const earlierRef = ref("");
const failureReason = computed(() => {
  const sync = invoicePanel.value?.data.synchronization;
  if (sync?.status !== "pending" || ["DATEV","generic"].includes(sync.destination) || !sync.last_failure_code) return "";
  if (sync.last_failure_code === "missing_account_mapping") return t("missingAccountMapping");
  if (sync.last_failure_code === "closed_period") return t("closedPeriod");
  return t("destinationRejected");
});
const invoiceStatusUnverified = ref(false);
function requireInvoiceStatusRead() {
  invoiceStatusUnverified.value = true;
  earlier.value = "";
  earlierRef.value = "";
}
const refreshInvoiceStatus = () => run(async () => {
  const panel = invoicePanel.value;
  if (!panel) return READ_ONLY_ORDER_ACTION;
  try {
    const data = exactInvoice(await api.getInvoice(props.companyId, panel.order_id, panel.shipmentId), {
      orderId: panel.order_id, shipmentId: panel.shipmentId, deliveryNote: panel.data.delivery_note,
    });
    if (invoicePanel.value !== panel) return READ_ONLY_ORDER_ACTION;
    if (data.invoice !== panel.data.invoice) throw new ApiError("server", 502, "The reply identifies a different invoice.");
    panel.data.synchronization = data.synchronization;
    invoiceStatusUnverified.value = false;
  } catch (failure) {
    if (invoicePanel.value === panel) requireInvoiceStatusRead();
    if (failure instanceof ApiError && ["authentication_required", "permission_denied"].includes(failure.code)) throw failure;
  }
  return READ_ONLY_ORDER_ACTION;
});
const transferStatus = computed(() => invoicePanel.value?.data.synchronization.status);
watch([invoicePanel, transferStatus], () => {
  earlier.value = "";
  earlierRef.value = "";
});
watch(invoicePanel, () => { invoiceStatusUnverified.value = false; });
const canRetryTransfer = computed(() => {
  const sync = invoicePanel.value?.data.synchronization;
  return !invoiceStatusUnverified.value && !!sync && !["DATEV","generic"].includes(sync.destination) && (
    sync.status === "pending" || (sync.status === "needs_reconciliation" &&
      (earlier.value === "not_posted" || (earlier.value === "posted" && !!earlierRef.value.trim())))
  );
});
function retryTransfer() {
  const panel = invoicePanel.value;
  const data = panel?.data;
  if (!panel || !data || actionsBlocked.value || !canRetryTransfer.value) return;
  const earlierPosting = earlier.value;
  const body = { company_id: props.companyId, invoice: data.invoice, operation_reference: crypto.randomUUID() };
  const payload = transferStatus.value === "needs_reconciliation" && earlierPosting
    ? { ...body, earlier_posting: earlierPosting, external_reference: earlierPosting === "posted" ? earlierRef.value.trim() : undefined }
    : body;
  const destination = data.synchronization.destination;
  return run(async () => {
    try {
      const r = await api.retryTransfer(payload);
      if (invoicePanel.value !== panel) return READ_ONLY_ORDER_ACTION;
      if (r?.invoice !== data.invoice || r.destination !== destination ||
        !["pending", "in_flight", "needs_reconciliation", "confirmed"].includes(r.status) ||
        (r.status === "confirmed" && (typeof r.external_reference !== "string" || !r.external_reference.trim()))) {
        throw new ApiError("server", 502, "Missing exact accounting transfer acknowledgement.");
      }
      data.synchronization = { status: r.status, destination: r.destination, external_reference: r.external_reference, last_failure_code: r.last_failure_code };
    } catch (failure) {
      // Verify the saved invoice before another attempt, even for a structured 5xx response.
      if (failure instanceof ApiError && !failure.uncertain && failure.status < 500 &&
          failure.code !== "transfer_not_retryable") throw failure;
      if (invoicePanel.value === panel) requireInvoiceStatusRead();
      return READ_ONLY_ORDER_ACTION;
    }
  });
}
type QuantityChoice = ShipmentQuantityChoice & Pick<ReturnOption, "sku">;
const returnSelection = ref<{ orderId: string; shipment?: OrderShipment; lines: ReturnChoice[] } | null>(null);
const selectedReturnLines = computed(() => chosenReturnQuantities(returnSelection.value?.lines ?? []));
const returnKey = returnAttemptKey(props.companyId, props.userLogin);
const returnStorageError = ref(false);
const returnSettled = ref(false);
const receivedReturn = ref<{ orderLabel: string; voucher: string } | null>(null);
function recoverReturn(): ReturnAttempt | null {
  try { return readReturnAttempt(sessionStorage, returnKey, props.companyId); }
  catch { returnStorageError.value = true; return null; }
}
const pendingReturn = ref<ReturnAttempt | null>(recoverReturn());
const returnBlocked = computed(() => actionsBlocked.value || !!pendingReturn.value || returnStorageError.value);
const returnHistory = ref<{ orderId: string; shipment?: OrderShipment; rows: ShipmentReturn[] } | null>(null);
function historyIsOpen(o: Order, shipment?: OrderShipment) {
  return returnHistory.value?.orderId === o.order_id && returnHistory.value.shipment?.shipment_id === shipment?.shipment_id;
}
async function refreshReturnHistory(o: Order, shipment?: OrderShipment) {
  const { returns } = await api.returnHistory(props.companyId, o.order_id, shipment?.shipment_id);
  returnHistory.value = { orderId: o.order_id, shipment, rows: returns };
}
const showReturnHistory = (o: Order, shipment?: OrderShipment) => runOrderRead(async () => {
  const closeOnly = historyIsOpen(o, shipment);
  returnHistory.value = null;
  if (!closeOnly) await refreshReturnHistory(o, shipment);
});
function returnSelectionIsOpen(o: Order, shipment?: OrderShipment) {
  return returnSelection.value?.orderId === o.order_id &&
    returnSelection.value.shipment?.shipment_id === shipment?.shipment_id;
}
const showReturnSelection = (o: Order, shipment?: OrderShipment) => runOrderRead(async () => {
  // Never leave the previous shipment's editable choices visible after a failed switch.
  returnSelection.value = null;
  const { lines } = await api.returnableItems(props.companyId, o.order_id, shipment?.shipment_id);
  returnSelection.value = { orderId: o.order_id, shipment, lines: lines.map((line) => ({ ...line, selected: "0", selectedSerials: [], lotQuantities: {} })) };
});
function needsPrebillingReturnGuidance(source: Order | OrderShipment) {
  return source.status === "dispatched" && !source.sales_invoice &&
    source.lines.reduce((total, line) => total + line.quantity, 0) > 1;
}
function receiveWholeReturn(o: Order, shipment?: OrderShipment) {
  if (returnBlocked.value) return;
  if (needsPrebillingReturnGuidance(shipment ?? o) &&
      !window.confirm(t("confirmUninvoicedWholeReturn", { reference: shipment?.delivery_note ?? o.external_order_id }))) return;
  void returnShipment(o, undefined, shipment);
}
const returnShipment = (o: Order, lines?: ReturnLine[], shipment?: OrderShipment) => run(async () => {
  if (pendingReturn.value || returnStorageError.value) return READ_ONLY_ORDER_ACTION;
  const delivery = shipment?.delivery_note;
  const request = { company_id: props.companyId, order_id: o.order_id, shipment_id: shipment?.shipment_id,
    operation_reference: crypto.randomUUID(), lines };
  const attempt = { request, orderLabel: o.external_order_id, delivery };
  try {
    const saved = readReturnAttempt(sessionStorage, returnKey, props.companyId);
    if (saved) { pendingReturn.value = saved; return READ_ONLY_ORDER_ACTION; }
    sessionStorage.setItem(returnKey, JSON.stringify(attempt));
  } catch {
    returnStorageError.value = true;
    return READ_ONLY_ORDER_ACTION;
  }
  pendingReturn.value = attempt;
  receivedReturn.value = null;
  await postReturnReceipt(attempt, false);
});

function clearReturnAttempt(attempt: ReturnAttempt) {
  try {
    const current = readReturnAttempt(sessionStorage, returnKey, props.companyId);
    if (current?.request.operation_reference === attempt.request.operation_reference) sessionStorage.removeItem(returnKey);
    pendingReturn.value = current && current.request.operation_reference !== attempt.request.operation_reference ? current : null;
    returnStorageError.value = returnSettled.value = false;
  } catch { returnStorageError.value = true; }
}

async function postReturnReceipt(attempt: ReturnAttempt, retry: boolean) {
  let result;
  try {
    result = await api.returnShipment(attempt.request);
    if (result?.order_id !== attempt.request.order_id || (attempt.delivery && result.delivery_note !== attempt.delivery) || !result.delivery_return
      || !["return_inspection", "partially_returned", "returned"].includes(result.status)) {
      throw new ApiError("server", 502, "Missing acknowledgement for the selected return.");
    }
  } catch (failure) {
    // A temporary HTTP server error can arrive after the quarantine receipt committed.
    if (failure instanceof ApiError && (failure.uncertain || failure.status >= 500)) return;
    if (!retry && failure instanceof ApiError && !["authentication_required", "permission_denied", "idempotency_conflict"].includes(failure.code)) {
      returnSettled.value = true;
      clearReturnAttempt(attempt);
    }
    throw failure;
  }
  receivedReturn.value = { orderLabel: attempt.orderLabel, voucher: result.delivery_return };
  returnSettled.value = true;
  clearReturnAttempt(attempt);
  returnSelection.value = null;
  const o = orders.value.find(row => row.order_id === attempt.request.order_id);
  const shipment = o?.shipments?.find(row => row.shipment_id === attempt.request.shipment_id);
  if (o && (!attempt.request.shipment_id || shipment) && historyIsOpen(o, shipment)) await refreshReturnHistory(o, shipment);
  if (o && portalReturns.value?.orderId === o.order_id) await loadPortalReturns(o);
}

const retryReturnReceipt = () => run(async () => {
  const attempt = pendingReturn.value;
  if (!attempt) return READ_ONLY_ORDER_ACTION;
  if (returnSettled.value) { clearReturnAttempt(attempt); return READ_ONLY_ORDER_ACTION; }
  await postReturnReceipt(attempt, true);
});
function submitReturnSelection(o: Order) {
  const selection = returnSelection.value;
  const lines = selectedReturnLines.value;
  if (selection?.orderId !== o.order_id || returnBlocked.value || !lines?.length) return;
  void returnShipment(o, lines, selection.shipment);
}
const inspectionKey = returnInspectionKey(props.companyId, props.userLogin);
const inspectionStorageProblem = ref(false);
function restorePendingInspection(): ReturnInspectionScope | null {
  try {
    const target = restoreInspectionScope(sessionStorage, inspectionKey, props.companyId);
    inspectionStorageProblem.value = false;
    return target;
  } catch {
    inspectionStorageProblem.value = true;
    return null;
  }
}
const pendingInspection = ref(restorePendingInspection());
function recheckInspectionStorage() {
  if (!pendingInspection.value && !busy.value) pendingInspection.value = restorePendingInspection();
}
function clearPendingInspection(scope: ReturnInspectionScope) {
  try {
    const saved = restoreInspectionScope(sessionStorage, inspectionKey, props.companyId);
    if (saved && (saved.company_id !== scope.company_id || saved.order_id !== scope.order_id ||
      saved.shipment_id !== scope.shipment_id || saved.return_id !== scope.return_id ||
      saved.delivery_return !== scope.delivery_return)) throw new Error("The stored return inspection changed.");
    sessionStorage.removeItem(inspectionKey);
    pendingInspection.value = null;
    inspectionStorageProblem.value = false;
  } catch { inspectionStorageProblem.value = true; }
}
const inspectionEvidence = ref<{ voucher: string; result: Extract<RecordedInspection, { status: "recorded" }> } | null>(null);
const inspectionReadState = ref<"unconfirmed" | "quarantined" | null>(null);
const inspectionBlocked = computed(() => returnBlocked.value || !!pendingInspection.value || inspectionStorageProblem.value);
let inspectionRecoveryRevision = 0;
const inspectReturn = (o: Order, disposition: "restock" | "scrap", shipment?: OrderShipment) => run(async () => {
  if (pendingReturn.value || returnStorageError.value || pendingInspection.value || inspectionStorageProblem.value) {
    return READ_ONLY_ORDER_ACTION;
  }
  const scope = {
    company_id: props.companyId,
    order_id: o.order_id,
    shipment_id: shipment?.shipment_id,
    return_id: (shipment ? shipment.return_id : o.partial_return_id) ?? null,
    delivery_return: (shipment ? shipment.delivery_return : o.delivery_return) ?? "",
  };
  if (!scope.delivery_return) throw new ApiError("server", 502, "Missing quarantine return reference.");
  const revision = ++inspectionRecoveryRevision;
  inspectionEvidence.value = null;
  inspectionReadState.value = null;
  // Save only a read target before transport; a reload must not lose an uncertain approval.
  try {
    const saved = restoreInspectionScope(sessionStorage, inspectionKey, props.companyId);
    if (saved) { pendingInspection.value = saved; return READ_ONLY_ORDER_ACTION; }
    sessionStorage.setItem(inspectionKey, JSON.stringify(scope));
    pendingInspection.value = scope;
  } catch {
    inspectionStorageProblem.value = true;
    return READ_ONLY_ORDER_ACTION;
  }
  try {
    const ack = await api.inspectReturn({
      company_id: scope.company_id,
      order_id: scope.order_id,
      shipment_id: scope.shipment_id,
      operation_reference: crypto.randomUUID(),
      return_id: scope.return_id || undefined,
      disposition,
      location_id: disposition === "restock" ? selectedReturnShelf.value[shipment?.shipment_id ?? o.order_id] : undefined,
    });
    if (!matchesReturnInspectionAcknowledgement(scope, disposition, ack)) {
      throw new ApiError("server", 502, "Could not verify the inspection for the selected quarantine receipt.");
    }
  } catch (failure) {
    if (revision !== inspectionRecoveryRevision) return READ_ONLY_ORDER_ACTION;
    if (!(failure instanceof ApiError) || !["validation_error", "location_not_found", "order_state"].includes(failure.code)) {
      return READ_ONLY_ORDER_ACTION;
    }
    clearPendingInspection(scope);
    throw failure;
  }
  if (revision !== inspectionRecoveryRevision) return READ_ONLY_ORDER_ACTION;
  clearPendingInspection(scope);
  if (historyIsOpen(o, shipment)) await refreshReturnHistory(o, shipment);
  if (portalReturns.value?.orderId === o.order_id) await loadPortalReturns(o);
});
const checkReturnInspection = () => run(async () => {
  const scope = pendingInspection.value;
  if (!scope || scope.company_id !== props.companyId) return READ_ONLY_ORDER_ACTION;
  const revision = ++inspectionRecoveryRevision;
  const result = await readReturnInspection(scope, api.returnHistory);
  if (revision !== inspectionRecoveryRevision || pendingInspection.value !== scope || props.companyId !== scope.company_id) return READ_ONLY_ORDER_ACTION;
  if (result.status !== "recorded") {
    inspectionReadState.value = result.status;
    return READ_ONLY_ORDER_ACTION;
  }
  inspectionEvidence.value = { voucher: scope.delivery_return, result };
  clearPendingInspection(scope);
  const order = orders.value.find(row => row.order_id === scope.order_id);
  const shipment = order?.shipments?.find(row => row.shipment_id === scope.shipment_id);
  if (order && (!scope.shipment_id || shipment) && historyIsOpen(order, shipment)) await refreshReturnHistory(order, shipment);
  if (order && portalReturns.value?.orderId === order.order_id) await loadPortalReturns(order);
});
async function openPrint(fetchHtml: () => Promise<string>) {
  if (props.printingAllowed === false) return;
  const revision = ++printRevision;
  error.value = null;
  try {
    const html = await fetchHtml();
    if (revision !== printRevision) return;
    const url = URL.createObjectURL(new Blob([html], { type: "text/html" }));
    try {
      window.open(url, "_blank", "noopener");
    } finally {
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    }
  } catch (e) {
    if (revision === printRevision) error.value = e as ApiError;
  }
}
const printInvoice = (o: Order, shipmentId?: string) => {
  const invoice = shipmentId ? o.shipments?.find(shipment => shipment.shipment_id === shipmentId)?.sales_invoice : o.sales_invoice;
  if (invoice) return openPrint(() => api.printInvoice(props.companyId, o.order_id, shipmentId, invoice));
};
const buildShort = ref<Record<string, { item_code: string; missing: number }[]>>({});
const assemble = (o: Order) =>
  run(async () => {
    const r = await api.assembleOrder({ company_id: props.companyId, order_id: o.order_id });
    buildShort.value[o.order_id] = r.shortages.map((s) => ({ ...s, item_code: r.skus?.[s.item_code] ?? s.item_code }));
  });
type TrackedCompletion = { orderId: string; request: Parameters<typeof api.completeBuild>[0] & { device_serial: string } };
const buildCompletionKey = "smartstock:pending-tracked-completion:" + JSON.stringify([props.companyId, props.userLogin]);
const finishedSerialPattern = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
const buildUuidPattern = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
function readTrackedCompletion(): TrackedCompletion | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(buildCompletionKey) ?? "null");
    const request = saved?.request;
    if (request?.company_id === props.companyId &&
        typeof saved.orderId === "string" && buildUuidPattern.test(saved.orderId) &&
        typeof request.work_order === "string" && request.work_order.length > 0 && request.work_order.length <= 140 &&
        typeof request.operation_reference === "string" && buildUuidPattern.test(request.operation_reference) &&
        typeof request.device_serial === "string" && finishedSerialPattern.test(request.device_serial)) {
      const { company_id, work_order, operation_reference, device_serial } = request;
      return { orderId: saved.orderId, request: { company_id, work_order, operation_reference, device_serial } };
    }
  } catch { /* No usable recovery record. */ }
  return null;
}
function clearTrackedCompletion(attempt: TrackedCompletion) {
  try {
    if (readTrackedCompletion()?.request.operation_reference === attempt.request.operation_reference) {
      sessionStorage.removeItem(buildCompletionKey);
    }
  } catch { /* The confirmed request can still be replayed safely after a reload. */ }
  pendingTrackedCompletion.value = null;
}
const buildSerialForm = ref<{ orderId: string; workOrder: string; serial: string } | null>(null);
const pendingTrackedCompletion = ref<TrackedCompletion | null>(readTrackedCompletion());
const buildSerialStorageError = ref(false);
const finishedSerial = ref<{ orderId: string; serial: string } | null>(null);
const validBuildSerial = computed(() => finishedSerialPattern.test(buildSerialForm.value?.serial ?? ""));
const completeBuild = (o: Order) => run(async () => {
  if (!o.work_order || pendingTrackedCompletion.value) return;
  buildSerialStorageError.value = false;
  const scope = { company_id: props.companyId, work_order: o.work_order };
  const options = await api.buildCompletionOptions(scope.company_id, scope.work_order);
  if (options?.serial_mode === "serial") {
    buildSerialForm.value = { orderId: o.order_id, workOrder: o.work_order, serial: "" };
    // Looking up tracking options did not change the order. A failing unrelated
    // list refresh must not leave this newly opened scan form disabled.
    return READ_ONLY_ORDER_ACTION;
  }
  if (options?.serial_mode !== "none") throw new ApiError("build_serial_unsupported", 409, "This serial tracking setup is not supported.");
  buildSerialForm.value = null;
  await api.completeBuild({ ...scope, operation_reference: crypto.randomUUID() });
});
async function sendTrackedCompletion(attempt: TrackedCompletion) {
  try {
    const result = await api.completeBuild(attempt.request);
    if (result?.device_serial !== attempt.request.device_serial) {
      throw new ApiError("server", 502, "Missing native serial confirmation.");
    }
    finishedSerial.value = { orderId: attempt.orderId, serial: result.device_serial };
    clearTrackedCompletion(attempt);
    buildSerialForm.value = null;
  } catch (error) {
    if (error instanceof ApiError && !error.uncertain && error.status < 500
      && !["authentication_required", "permission_denied"].includes(error.code)) clearTrackedCompletion(attempt);
    throw error;
  }
}
const retryTrackedCompletion = () => run(async () => {
  if (pendingTrackedCompletion.value) await sendTrackedCompletion(pendingTrackedCompletion.value);
});
const confirmBuildSerial = (o: Order) => run(async () => {
  if (!buildSerialForm.value || buildSerialForm.value.orderId !== o.order_id || buildSerialForm.value.workOrder !== o.work_order
    || !validBuildSerial.value || !o.work_order || pendingTrackedCompletion.value) return;
  const attempt = { orderId: o.order_id, request: { company_id: props.companyId, work_order: o.work_order,
    operation_reference: crypto.randomUUID(), device_serial: buildSerialForm.value.serial } };
  buildSerialStorageError.value = false;
  // Never post a scanned unit until its exact request can be recovered in this tab.
  try {
    sessionStorage.setItem(buildCompletionKey, JSON.stringify(attempt));
  } catch {
    buildSerialStorageError.value = true;
    return;
  }
  pendingTrackedCompletion.value = attempt;
  await sendTrackedCompletion(attempt);
});
const confirmationStorageIssue = ref(false);
const confirmationKey = "smartstock:pending-order-confirmations:" + JSON.stringify([props.companyId, props.userLogin]);
function recoverConfirmations() {
  try {
    return new Map(readCancellationHolds(sessionStorage, confirmationKey, props.companyId)
      .map(target => [target.orderId, { target, shortage: false }]));
  } catch {
    confirmationStorageIssue.value = true;
    return new Map<string, { target: CancellationTarget; shortage: boolean }>();
  }
}
const confirmationHolds = ref(recoverConfirmations());
function releaseConfirmation(target: CancellationTarget) {
  try {
    clearCancellationHold(sessionStorage, confirmationKey, target);
    confirmationHolds.value.delete(target.orderId);
    confirmationStorageIssue.value = false;
  } catch { confirmationStorageIssue.value = true; }
}
const pendingConfirmations = computed(() => [...confirmationHolds.value.values()]);
const confirmationEvidence = ref<{ target: CancellationTarget; salesOrder: string } | null>(null);
let confirmationReadRevision = 0;

function orderDecisionMayHaveCommitted(failure: unknown): boolean {
  return failure instanceof TypeError ||
    (failure instanceof ApiError && (failure.uncertain || failure.status >= 500));
}

const confirm = (o: Order) => run(async () => {
  if (confirmationStorageIssue.value || confirmationHolds.value.has(o.order_id) || heldCancellations.value.has(o.order_id)) return READ_ONLY_ORDER_ACTION;
  const target = { companyId: props.companyId, orderId: o.order_id, orderReference: o.external_order_id };
  const revision = ++confirmationReadRevision;
  confirmationEvidence.value = null;
  try { rememberCancellationHold(sessionStorage, confirmationKey, target); }
  catch { confirmationStorageIssue.value = true; return READ_ONLY_ORDER_ACTION; }
  confirmationHolds.value.set(target.orderId, { target, shortage: false });
  try {
    const reply = await api.confirmOrder({ company_id: target.companyId, order_id: target.orderId });
    if (reply?.order_id !== target.orderId || !["confirmed", "shortage"].includes(reply.status)) {
      throw new ApiError("server", 502, "Missing order confirmation acknowledgement.");
    }
  } catch (failure) {
    if (revision !== confirmationReadRevision || props.companyId !== target.companyId) return READ_ONLY_ORDER_ACTION;
    if (orderDecisionMayHaveCommitted(failure)) return READ_ONLY_ORDER_ACTION;
    releaseConfirmation(target);
    throw failure;
  }
  if (revision === confirmationReadRevision && props.companyId === target.companyId) releaseConfirmation(target);
});

const checkConfirmation = (target: CancellationTarget) => run(async () => {
  if (props.companyId !== target.companyId || !confirmationHolds.value.has(target.orderId)) return READ_ONLY_ORDER_ACTION;
  const revision = ++confirmationReadRevision;
  const recorded = await readOrderConfirmation(target, api.cancellationOrderLookup);
  if (revision !== confirmationReadRevision || props.companyId !== target.companyId) return READ_ONLY_ORDER_ACTION;
  if (recorded.status !== "confirmed") {
    confirmationHolds.value.set(target.orderId, { target, shortage: recorded.status === "shortage" });
    return READ_ONLY_ORDER_ACTION;
  }
  releaseConfirmation(target);
  confirmationEvidence.value = { target, salesOrder: recorded.salesOrder };
});
const cancellationKey = cancellationHoldKey(props.companyId, props.userLogin);
const cancellationStorageWarning = ref(false);
function recoverCancellations() {
  try {
    return new Map(readCancellationHolds(sessionStorage, cancellationKey, props.companyId).map(target => [target.orderId, target]));
  } catch {
    cancellationStorageWarning.value = true;
    return new Map<string, CancellationTarget>();
  }
}
const heldCancellations = ref(recoverCancellations());
function releaseCancellation(target: CancellationTarget) {
  try {
    clearCancellationHold(sessionStorage, cancellationKey, target);
    heldCancellations.value.delete(target.orderId);
    checkedUnresolved.value.delete(target.orderId);
    cancellationStorageWarning.value = false;
  } catch { cancellationStorageWarning.value = true; }
}
const pendingCancellations = computed(() => [...heldCancellations.value.values()]);
const checkedUnresolved = ref(new Set<string>());
const cancellationEvidence = ref<{ target: CancellationTarget; status: Exclude<RecordedCancellation, "unconfirmed"> } | null>(null);
let cancellationReadRevision = 0;
const cancel = (o: Order) => run(async () => {
  if (heldCancellations.value.has(o.order_id) || cancellationStorageWarning.value) return READ_ONLY_ORDER_ACTION;
  if (loadingPickOrder.value === o.order_id || picklist.value?.order_id === o.order_id) closePickList();
  const target = { companyId: props.companyId, orderId: o.order_id, orderReference: o.external_order_id };
  const revision = ++cancellationReadRevision;
  cancellationEvidence.value = null;
  try { rememberCancellationHold(sessionStorage, cancellationKey, target); }
  catch { cancellationStorageWarning.value = true; return READ_ONLY_ORDER_ACTION; }
  heldCancellations.value.set(target.orderId, target);
  try {
    const reply = await api.cancelOrder({ company_id: target.companyId, order_id: target.orderId });
    if (reply?.order_id !== target.orderId || !["cancelled", "return_pending"].includes(reply.status)) {
      throw new ApiError("server", 502, "Missing cancellation acknowledgement.");
    }
  } catch (failure) {
    if (revision !== cancellationReadRevision || props.companyId !== target.companyId) return READ_ONLY_ORDER_ACTION;
    if (orderDecisionMayHaveCommitted(failure)) return READ_ONLY_ORDER_ACTION;
    releaseCancellation(target);
    throw failure;
  }
  if (revision === cancellationReadRevision && props.companyId === target.companyId) releaseCancellation(target);
});
const checkCancellation = (target: CancellationTarget) => run(async () => {
  if (props.companyId !== target.companyId || !heldCancellations.value.has(target.orderId)) return READ_ONLY_ORDER_ACTION;
  const revision = ++cancellationReadRevision;
  const status = await readOrderCancellation(target, api.cancellationOrderLookup);
  if (revision !== cancellationReadRevision || props.companyId !== target.companyId) return READ_ONLY_ORDER_ACTION;
  if (status === "unconfirmed") {
    checkedUnresolved.value.add(target.orderId);
    return READ_ONLY_ORDER_ACTION;
  }
  releaseCancellation(target);
  cancellationEvidence.value = { target, status };
});
const unconfirmedPicks = ref(new Set<string>());
const pickScope = (orderId: string) => JSON.stringify([props.companyId, props.userLogin, orderId]);
const pickNeedsReview = (orderId: string) => unconfirmedPicks.value.has(pickScope(orderId));
function handlePickFailure(orderId: string, scope: string, error: unknown) {
  if (scope === pickScope(orderId) && error instanceof ApiError) {
    if (error.uncertain || error.status >= 500) {
      unconfirmedPicks.value.add(scope);
      closePickList();
      return;
    }
    if (error.code === "pick_reservation_changed") closePickList();
  }
  throw error;
}
function closePickList() {
  pickListRevision++;
  loadingPickOrder.value = "";
  picklist.value = null;
}
function openPickList(o: Order, data: Awaited<ReturnType<typeof api.pickList>>) {
  picklist.value = { order_id: o.order_id, lines: data.lines, picked: data.picked ?? [] };
  collect.value = Object.fromEntries(data.lines.map((line) => [lineKey(line), String(line.quantity)]));
  collectSerials.value = {};
}
const showPickList = async (o: Order) => {
  if (actionsBlocked.value) return;
  const wasSelected = loadingPickOrder.value === o.order_id || picklist.value?.order_id === o.order_id;
  closePickList();
  if (wasSelected) return;
  error.value = null;
  loadingPickOrder.value = o.order_id;
  const revision = pickListRevision;
  try {
    const data = await api.pickList(props.companyId, o.order_id);
    if (revision === pickListRevision) openPickList(o, data);
  } catch (e) {
    if (revision === pickListRevision) error.value = e as ApiError;
  } finally {
    if (revision === pickListRevision) loadingPickOrder.value = "";
  }
};
const pick = (o: Order) => run(async () => {
  if (pickNeedsReview(o.order_id)) return READ_ONLY_ORDER_ACTION;
  const scope = pickScope(o.order_id);
  closePickList();
  const revision = pickListRevision;
  const data = await api.pickList(props.companyId, o.order_id);
  if (revision !== pickListRevision) return;
  if (o.status === "picking" || data.picked?.length || data.lines.some((line) => line.requires_serials)) {
    openPickList(o, data);
    return READ_ONLY_ORDER_ACTION;
  }
  if (!data.lines.length || data.lines.some(line => !line.reservation_id?.trim())) {
    throw new ApiError("server", 502, "The current reservations could not be verified. Refresh the pick list.");
  }
  const picked = data.lines.map(line => ({
    reservation_id: line.reservation_id, location_id: line.location_id, sku: line.sku, quantity: line.quantity,
  }));
  try {
    await api.confirmPick({ company_id: props.companyId, order_id: o.order_id, picked });
  } catch (failure) {
    return handlePickFailure(o.order_id, scope, failure);
  }
  picklist.value = null;
});
const pickCollected = (o: Order) =>
  run(async () => {
    const selected = picklist.value;
    if (selected?.order_id !== o.order_id || !canConfirmCollected.value) return;
    const scope = pickScope(o.order_id);
    const picked = selected.lines.map((line) => {
      const serials = line.requires_serials ? scans(line) : [];
      return { ...(line.reservation_id ? { reservation_id: line.reservation_id } : {}),
        location_id: line.location_id, sku: line.sku, quantity: collectedQuantity(line),
        ...(serials.length ? { serial_numbers: serials } : {}) };
    });
    try {
      await api.confirmPick({ company_id: props.companyId, order_id: o.order_id, picked });
    } catch (failure) {
      return handlePickFailure(o.order_id, scope, failure);
    }
    unconfirmedPicks.value.delete(scope);
    picklist.value = null;
  });
const printParts = (o: Order) => openPrint(() => api.printBuildPickList(props.companyId, o.work_order ?? ""));
const print = (o: Order, document: "pick_list" | "delivery_note", shipmentId?: string) => {
  const delivery = shipmentId ? o.shipments?.find(row => row.shipment_id === shipmentId)?.delivery_note : undefined;
  if (document === "delivery_note" && shipmentId && !delivery) return;
  return openPrint(() => api.printDocument(props.companyId, o.order_id, document, shipmentId, delivery));
};
type ShipmentLine = { item_code: string; quantity: number };
type DispatchAttempt = {
  request: { company_id: string; order_id: string; operation_reference: string; lines: ShipmentLine[] };
  orderLabel: string;
};
const shipmentKey = "smartstock:pending-shipment:" + JSON.stringify([props.companyId, props.userLogin]);
const pendingShipment = ref<DispatchAttempt | null>(readPendingShipment());
const shipmentStorageError = ref(false);
const shipmentStatusUnconfirmed = ref(false);
const verifiedShipmentNote = ref("");
const temporaryOrderListFailure = computed(() => !!refreshError.value &&
  (refreshError.value.uncertain || refreshError.value.status >= 500));
const shipmentReadVisible = computed(() => (loaded.value || temporaryOrderListFailure.value) &&
  !["permission_denied", "authentication_required"].some(code => code === refreshError.value?.code || code === error.value?.code));
const shipmentCheckBlocked = computed(() => !shipmentReadVisible.value || busy.value ||
  (!!refreshError.value && !temporaryOrderListFailure.value));
let shipmentReadRevision = 0;
onBeforeUnmount(() => { ++shipmentReadRevision; });
const dispatchSelection = ref<{ orderId: string; lines: QuantityChoice[] } | null>(null);
const selectedShipmentLines = computed(() => chosenShipmentQuantities(dispatchSelection.value?.lines ?? []));
function submitSelectedShipment(o: Order) {
  const lines = selectedShipmentLines.value;
  if (actionsBlocked.value || pendingShipment.value || dispatchSelection.value?.orderId !== o.order_id || !lines?.length) return;
  void dispatchShipment(o, lines);
}

function validShipmentLines(lines: unknown): lines is ShipmentLine[] {
  return Array.isArray(lines) && lines.length >= 1 && lines.length <= 100 &&
    lines.every(line => line && typeof line.item_code === "string" && line.item_code.length > 0 &&
      Number.isInteger(line.quantity) && line.quantity > 0 && line.quantity <= 999999) &&
    new Set(lines.map(line => line.item_code)).size === lines.length;
}
function storedShipment(): DispatchAttempt | null {
  const raw = sessionStorage.getItem(shipmentKey);
  if (raw === null) return null;
  const saved = JSON.parse(raw);
  const request = saved?.request;
  if (request?.company_id !== props.companyId || typeof request.order_id !== "string" ||
      !request.order_id.trim() || typeof request.operation_reference !== "string" ||
      !request.operation_reference.trim() || !validShipmentLines(request.lines) ||
      typeof saved.orderLabel !== "string") throw new Error("Stored shipment reference is unreadable.");
  return saved;
}
function readPendingShipment(): DispatchAttempt | null {
  try { return storedShipment(); } catch { return null; }
}
function canStartShipment(): boolean {
  if (pendingShipment.value) return false;
  shipmentStorageError.value = false;
  try {
    pendingShipment.value = storedShipment();
    if (pendingShipment.value) {
      verifiedShipmentNote.value = "";
      shipmentStatusUnconfirmed.value = false;
      return false;
    }
    return true;
  } catch {
    shipmentStorageError.value = true;
    return false;
  }
}
function clearShipment(attempt: DispatchAttempt): boolean {
  try {
    const saved = storedShipment();
    if (!saved) return true;
    if (saved.request.operation_reference !== attempt.request.operation_reference ||
        saved.request.order_id !== attempt.request.order_id) return false;
    sessionStorage.removeItem(shipmentKey);
    return sessionStorage.getItem(shipmentKey) === null;
  } catch {
    return false;
  }
}
function discardShipment() {
  if (busy.value || !pendingShipment.value) return;
  shipmentStorageError.value = !clearShipment(pendingShipment.value);
  if (!shipmentStorageError.value) {
    pendingShipment.value = null;
    dispatchSelection.value = null;
    shipmentStatusUnconfirmed.value = false;
    error.value = null;
  }
}
const checkShipment = () => runOrderRead(async () => {
  const attempt = pendingShipment.value;
  if (!attempt) return;
  shipmentStatusUnconfirmed.value = false;
  shipmentStorageError.value = false;
  const revision = ++shipmentReadRevision;
  const { company_id, order_id, operation_reference } = attempt.request;
  const result = await api.dispatchResult(company_id, order_id, operation_reference);
  if (revision !== shipmentReadRevision || attempt !== pendingShipment.value) return;
  if (result.status === "unconfirmed") {
    shipmentStatusUnconfirmed.value = true;
    return;
  }
  verifiedShipmentNote.value = result.delivery_note;
  shipmentStorageError.value = !clearShipment(attempt);
  if (!shipmentStorageError.value) {
    pendingShipment.value = null;
    dispatchSelection.value = null;
  }
}, shipmentCheckBlocked.value);
async function reviewDispatchInspection(orderId: string, event: Event) {
  const row = (event.currentTarget as HTMLElement).closest('[data-test="order"]');
  inspectionTarget.value = orderId;
  await nextTick();
  row?.querySelector<HTMLElement>('[data-test="assembly-inspection-heading"]')?.focus();
}
async function requestDispatch(request: Parameters<typeof api.dispatchOrder>[0]) {
  try {
    return await api.dispatchOrder(request);
  } catch (failure) {
    if (isDispatchInspectionError(failure)) {
      dispatchInspectionOrder.value = request.order_id;
    }
    throw failure;
  }
}
async function postShipment(attempt: DispatchAttempt, retry: boolean) {
  try {
    const result = await requestDispatch(attempt.request);
    shipmentStorageError.value = !clearShipment(attempt);
    if (shipmentStorageError.value) {
      verifiedShipmentNote.value = result.delivery_note;
    } else {
      pendingShipment.value = null;
      dispatchSelection.value = null;
    }
  } catch (failure) {
    // Even a structured 5xx is not proof that dispatch did not commit.
    // The shipment-specific pending banner already explains an uncertain outcome.
    if (failure instanceof ApiError && (failure.uncertain || failure.status >= 500)) return;
    if (!retry && failure instanceof ApiError && failure.code !== "authentication_required") {
      shipmentStorageError.value = !clearShipment(attempt);
      if (!shipmentStorageError.value) pendingShipment.value = null;
    }
    throw failure;
  }
}
const retryShipment = () => run(async () => {
  shipmentStorageError.value = false;
  shipmentStatusUnconfirmed.value = false;
  if (pendingShipment.value && !verifiedShipmentNote.value) await postShipment(pendingShipment.value, true);
});
const dispatch = (o: Order) => run(async () => {
  if (!canStartShipment()) return READ_ONLY_ORDER_ACTION;
  await requestDispatch({ company_id: props.companyId, order_id: o.order_id });
});
const chooseShipment = (o: Order, fillRemaining = false) => runOrderRead(async () => {
  dispatchSelection.value = null;
  // Recover a retained confirmation before even offering a new shipment.
  if (!canStartShipment()) return;
  const { lines } = await api.shipmentOptions(props.companyId, o.order_id);
  dispatchSelection.value = {
    orderId: o.order_id,
    lines: lines.map((line) => ({ ...line, selected: fillRemaining ? String(line.quantity) : "0" })),
  };
});
const dispatchShipment = (o: Order, selected: ShipmentLine[]) => run(async () => {
  if (!canStartShipment()) return READ_ONLY_ORDER_ACTION;
  if (!validShipmentLines(selected)) throw new ApiError("validation_error", 400, "Invalid shipment quantities.");
  const attempt: DispatchAttempt = {
    request: { company_id: props.companyId, order_id: o.order_id, operation_reference: crypto.randomUUID(), lines: selected },
    orderLabel: orderLabel(o),
  };
  if (!canStartShipment()) return READ_ONLY_ORDER_ACTION;
  try {
    const marker = JSON.stringify(attempt);
    sessionStorage.setItem(shipmentKey, marker);
    if (sessionStorage.getItem(shipmentKey) !== marker) throw new Error("Shipment reference was not saved.");
  } catch {
    shipmentStorageError.value = true;
    return READ_ONLY_ORDER_ACTION;
  }
  pendingShipment.value = attempt;
  verifiedShipmentNote.value = "";
  shipmentStatusUnconfirmed.value = false;
  await postShipment(attempt, false);
});
const giveBack = (o: Order) => run(() => api.confirmReturn({ company_id: props.companyId, order_id: o.order_id }));
function closeOrderPanels() {
  closePickList();
  dispatchSelection.value = null;
  returnSelection.value = null;
  returnHistory.value = null;
  invoicePanel.value = null;
  billingReview.value = null;
  portalReturns.value = null;
  carrierTarget.value = "";
}
onMounted(() => {
  document.addEventListener("visibilitychange", discardHiddenFulfillmentPreview);
  window.addEventListener("pagehide", discardFulfillmentPreview);
  void load(1, props.initialOrderReference || props.initial || "", props.status ?? "").then(async () => {
    if (props.initialOrderReference) orderQuery.value = orders.value[0]?.display_code ?? "";
    if (!props.initialInvoice) return;
    const order = orders.value.find(o => o.display_code === props.initial);
    if (!order) return;
    const shipment = order.shipments?.find(s => s.sales_invoice === props.initialInvoice);
    if (shipment || order.sales_invoice === props.initialInvoice) {
      await showInvoice(order, shipment?.shipment_id);
      await nextTick();
      document.querySelector<HTMLElement>('[data-test="invoice-panel"]')?.scrollIntoView?.({ block: "center" });
    }
  });
  void loadReviews();
});
onBeforeUnmount(() => {
  document.removeEventListener("visibilitychange", discardHiddenFulfillmentPreview);
  window.removeEventListener("pagehide", discardFulfillmentPreview);
});
</script>

<template>
  <section class="space-y-6" data-test="orders">
    <CustomerPayment v-if="paymentOrder" :order="paymentOrder" :company-id="companyId" :label="orderLabel(paymentOrder)" @cancel="paymentOrder = undefined" @saved="paymentSaved" />
    <div v-if="error && !showDispatchInspectionInline" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="orders-error">✕ {{ t("errors." + error.code) }}</div>

    <div v-if="refreshError" class="rounded border border-amber-600 p-3">
      <p role="alert" data-test="orders-refresh-error">{{ t(
        ['permission_denied', 'authentication_required'].includes(refreshError.code) ? "errors." + refreshError.code : "ordersRefreshFailed"
      ) }}</p>
      <button type="button" :class="[button, 'mt-2 border border-slate-500']" :disabled="busy" data-test="orders-refresh" @click="retryLoad()">{{ t("ordersRefreshRetry") }}</button>
    </div>
    <!-- This reference-specific read remains available during a temporary list outage. -->
    <template v-if="shipmentReadVisible">
      <p v-if="shipmentStorageError" role="alert" data-test="shipment-storage-error">{{ t("shipmentStorageError") }}</p>
      <p v-if="verifiedShipmentNote" role="status" data-test="shipment-recorded">
        {{ t("shipmentRecorded", { note: verifiedShipmentNote }) }}
      </p>
      <div v-if="pendingShipment" :class="[card, 'space-y-2 border-amber-600']" data-test="shipment-pending">
        <p role="alert">{{ t("shipmentPending", { order: pendingShipment.orderLabel }) }}</p>
        <p v-if="shipmentStatusUnconfirmed" role="status" data-test="shipment-unconfirmed">{{ t("shipmentUnconfirmed") }}</p>
        <button type="button" :class="[button, 'me-2 border border-slate-500']" :disabled="shipmentCheckBlocked" data-test="shipment-check" @click="checkShipment">{{ t("shipmentCheck") }}</button>
        <button type="button" :class="[button, 'me-2 border border-slate-500']" :disabled="actionsBlocked || !!verifiedShipmentNote" data-test="shipment-retry" @click="retryShipment">{{ t("shipmentRetry") }}</button>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked" @click="discardShipment">{{ t("shipmentDiscard") }}</button>
      </div>
    </template>
    <template v-if="loaded && error?.code !== 'permission_denied' && refreshError?.code !== 'permission_denied' && refreshError?.code !== 'authentication_required'">
      <p v-if="invoiceIssueStorage" role="alert" data-test="invoice-issue-storage">
        {{ t(invoiceIssueStorage === 'cleanup' ? "repairActivityCleanupError" : "invoiceIssueStorageBlocked") }}
      </p>
      <div v-if="pendingInvoiceIssue" class="space-y-2 rounded border border-amber-600 p-3" data-test="invoice-issue-pending">
        <p v-if="invoiceIssueStorage !== 'cleanup'" role="status">
          {{ t(invoiceReferenceLabel(pendingInvoiceIssue) ? "invoiceIssueUnclear" : "invoiceIssueUnclearReload",
            { reference: invoiceReferenceLabel(pendingInvoiceIssue) }) }}
        </p>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked"
          data-test="invoice-issue-check" @click="checkIssuedInvoice">
          {{ t(invoiceIssueStorage === 'cleanup' ? "quoteRetryCleanup" : "invoiceIssueCheck") }}
        </button>
      </div>
      <p v-if="invoiceNotYetFound" role="status" data-test="invoice-issue-not-found">
        {{ t(invoiceReferenceLabel(invoiceNotYetFound) ? "invoiceIssueNotFound" : "invoiceIssueNotFoundReload",
          { reference: invoiceReferenceLabel(invoiceNotYetFound) }) }}
      </p>
      <p v-if="recoveredInvoiceNumber" role="status" data-test="invoice-issue-recovered">
        {{ t("invoiceIssueRecovered", { invoice: recoveredInvoiceNumber }) }}
      </p>
      <nav class="order-tabs flex flex-wrap gap-2" :aria-label="t('ordersTitle')">
        <button v-for="tab in tabs" :key="tab" type="button"
          :class="['action',{primary:entry===tab}]" :aria-pressed="entry===tab" :data-test="'tab-'+tab" @click="selectTab(tab)">{{ t(tab) }}</button>
      </nav>
      <PCBuilder v-if="caps && tabs.includes('pcTitle') && visited.has('pcTitle')" v-show="entry==='pcTitle'" expanded :company="companyId" :caps="caps" @changed="retryLoad()" />
      <QuickOrder v-if="visited.has('newDirect')" v-show="entry==='newDirect'" :key="companyId" :company-id="companyId" :blocked="actionsBlocked" @saved="orderSaved" />
      <Quotes v-if="visited.has('navQuotes')" v-show="entry==='navQuotes'" :company-id="companyId" :user-login="userLogin" @converted="orderSaved" />
      <div v-show="entry==='sellerFiles'" class="space-y-3">
      <form novalidate :class="[card, 'space-y-3']" @submit.prevent="send(false)">
        <h2 id="importTitle" tabindex="-1" class="text-lg font-semibold">{{ t("importTitle") }}</h2>
        <p class="text-sm">{{ t("importTemplateHint") }}</p>
        <button type="button" :class="[button, 'border border-slate-500 px-3']" data-test="import-template" @click="downloadImportTemplate()">{{ t("importTemplate") }}</button>
        <div>
          <label class="block"><span class="font-medium">{{ t("importSeller") }}</span>
            <input v-model="seller" :readonly="importDraftLocked" :aria-invalid="importFieldErrors.seller_account ? true : undefined" :aria-describedby="importFieldErrors.seller_account ? 'orders-import-seller-error' : undefined" autocomplete="off" :class="input" data-test="import-seller" />
          </label>
          <p v-if="importFieldErrors.seller_account" id="orders-import-seller-error" role="alert" class="mt-1 text-sm text-red-900 dark:text-red-300">{{ t("importSellerInvalid") }}</p>
        </div>
        <div>
          <label class="block"><span class="font-medium">{{ t("importMarketplace") }}</span>
            <input v-model="marketplace" :readonly="importDraftLocked" :aria-invalid="importFieldErrors.marketplace ? true : undefined" :aria-describedby="importFieldErrors.marketplace ? 'orders-import-marketplace-error' : undefined" autocomplete="off" :class="input" data-test="import-marketplace" />
          </label>
          <p v-if="importFieldErrors.marketplace" id="orders-import-marketplace-error" role="alert" class="mt-1 text-sm text-red-900 dark:text-red-300">{{ t("importMarketplaceInvalid") }}</p>
        </div>
        <label class="block"><span class="font-medium">{{ t("importChooseFile") }}</span>
          <input type="file" accept=".csv,.tsv,.txt,text/csv,text/tab-separated-values,text/plain" :disabled="importDraftLocked" class="sr-only peer" data-test="import-picker" @change="openImportFile" />
          <span class="action mx-2 inline-block cursor-pointer peer-focus-visible:ring-2 peer-disabled:opacity-50">{{ t("chooseFile") }}</span>
          <bdi role="status">{{ selectedFile || t("noFile") }}</bdi>
        </label>
        <p v-if="fileReading" role="status">{{ t("importFileReading") }}</p>
        <p v-if="fileReadError" role="alert" class="text-sm text-red-900 dark:text-red-300" data-test="import-read-error">{{ t(fileReadError) }}</p>
        <div>
          <label class="block"><span class="font-medium">{{ t("importFile") }}</span>
            <textarea dir="ltr" v-model="fileText" :readonly="importDraftLocked" :aria-invalid="importFieldErrors.file_text ? true : undefined" :aria-describedby="importFieldErrors.file_text ? 'orders-import-file-error' : undefined" rows="5" spellcheck="false" :class="[input, 'font-mono text-sm']" data-test="import-file" @input="resetFileRead"></textarea>
          </label>
          <p v-if="importFieldErrors.file_text" id="orders-import-file-error" role="alert" class="mt-1 text-sm text-red-900 dark:text-red-300">{{ importFieldErrors.file_text }}</p>
        </div>
        <div class="flex gap-2">
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="importBlocked" data-test="import-preview" @click="send(true)">{{ t("importPreview") }}</button>
          <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="importBlocked || importUnconfirmed || importStorageIssue || !!holdFingerprint" data-test="import-run">{{ t("importRun") }}</button>
        </div>
        <p v-if="importStorageIssue" role="alert" data-test="import-hold-storage">{{ t("importHoldStorage") }}</p>
        <p v-if="importFingerprintMismatch" role="alert" data-test="import-hold-mismatch">{{ t("importHoldMismatch") }}</p>
        <p v-if="importUnconfirmed" role="alert" class="rounded border border-amber-600 p-3 text-sm" data-test="import-unconfirmed">{{ t(importDraftReselect ? "importHoldReselect" : importNeedsReconciliation ? "importNeedsReconciliation" : "importUnconfirmed") }}</p>
        <p v-if="importAlreadyPresent" role="status" data-test="import-already-present">{{ t("importAlreadyPresent") }}</p>
        <div v-if="result" role="status" class="rounded border border-slate-400 p-3 text-sm" data-test="import-result">
          <p class="font-medium">{{ result.dry_run ? t("importPreviewNote") : t("importDoneNote") }}</p>
          <p><span data-test="import-new">{{ t("importNew") }}: {{ result.orders_new }}</span> · <span data-test="import-dup">{{ t("importDuplicate") }}: {{ result.orders_duplicate }}</span> · <span data-test="import-review">{{ t("importReview") }}: {{ result.orders_review }}</span></p>
          <div v-if="importUnconfirmed && importNeedsReconciliation && result.preview_missing_order_refs?.length" class="mt-2" data-test="import-missing-refs">
            <p>{{ t("importMissingRefs", { shown: numberFormat.format(result.preview_missing_order_refs.length), total: numberFormat.format(result.orders_new) }) }}</p>
            <ul class="list-disc ps-5"><li v-for="ref in result.preview_missing_order_refs" :key="ref"><bdi class="code">{{ ref }}</bdi></li></ul>
          </div>
          <p v-if="(result.problems_total ?? 0) > result.problems.length" class="mt-2 font-medium" data-test="import-problem-limit">
            {{ t("importProblemLimit", { shown: numberFormat.format(result.problems.length), total: numberFormat.format(result.problems_total ?? result.problems.length) }) }}
          </p>
          <ul v-if="result.problems.length" class="mt-2 list-disc ps-5">
            <li v-for="(p, i) in result.problems" :key="i" data-test="import-problem">
              {{ t("importRow") }} {{ p.row }}:
              <span v-if="publicReference(p.order_id)">{{ t("importProblemOrder") }} <bdi class="code" data-test="import-problem-ref">{{ p.order_id }}</bdi> · </span>
              <span class="code">{{ p.reason }}</span> {{ p.detail }}
            </li>
          </ul>
        </div>
      </form>

      <div :class="card" :aria-busy="reviewsLoading" data-test="review-panel">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 class="text-lg font-semibold">{{ t("reviewTitle") }}</h2>
          <button type="button" :class="[button, 'border border-slate-500 px-3']" :disabled="reviewsLoading" data-test="review-refresh" @click="loadReviews()">{{ t("reviewReadRetry") }}</button>
        </div>
        <p v-if="reviewsFailed" role="alert" data-test="review-error">{{ t("reviewReadFailed") }}</p>
        <p v-else-if="!reviews.length" role="status" :data-test="reviewsLoading ? 'review-loading' : 'review-empty'">
          {{ t(reviewsLoading ? "reviewReading" : "reviewEmpty") }}
        </p>
        <ul v-else class="space-y-2 text-sm">
          <li v-for="r in reviews" :key="r.review_id" class="rounded border border-amber-600 bg-amber-50 p-2 dark:bg-amber-950" data-test="review-row">
            <span class="code" data-test="review-ref">{{ publicReference(r.external_order_id) }}</span> · {{ t("importRow") }} {{ r.row }} · {{ t(REASON[r.reason] ?? "importReview") }}<span v-if="r.detail"> — {{ r.detail }}</span>
            <button type="button" :class="[button, 'ms-2 border border-slate-500 px-2']" :disabled="actionsBlocked || reviewsLoading" data-test="review-resolve" @click="resolveReview(r)">{{ t("reviewResolve") }}</button>
          </li>
        </ul>
        <nav v-if="reviews.length && reviewLastPage > 1" :aria-label="t('reviewTitle')" class="mt-4 flex flex-wrap items-center gap-3">
          <button type="button" :class="[button, 'border border-slate-500 px-3']" :disabled="reviewsLoading || reviewPage <= 1" data-test="review-prev" @click="loadReviews(reviewPage - 1)">{{ t("reportPrevious") }}</button>
          <span aria-live="polite" data-test="review-page">{{ t("ordersPage", { page: reviewPage, pages: reviewLastPage }) }}</span>
          <button type="button" :class="[button, 'border border-slate-500 px-3']" :disabled="reviewsLoading || reviewPage >= reviewLastPage" data-test="review-next" @click="loadReviews(reviewPage + 1)">{{ t("reportNext") }}</button>
        </nav>
      </div>

      </div>
      <div v-show="entry==='ordersTitle'" :class="card" data-test="orders-list">
        <p v-if="saved" role="status" class="mb-2" data-test="order-saved">{{ saved.message }} <bdi class="code" dir="ltr">{{ saved.code }}</bdi></p>
        <details class="float-end ms-2 open:float-none open:ms-0 open:mb-3" @toggle="lookupOpened ||= ($event.target as HTMLDetailsElement).open">
          <summary class="action cursor-pointer">{{ t("pcWarranty") }}</summary>
          <SerialLookup v-if="lookupOpened" :company="companyId" />
        </details>
        <h2 id="ordersTitle" ref="orderHeading" tabindex="-1" class="mb-3 text-xl font-semibold">{{ t("ordersTitle") }}</h2>
        <a v-if="pinnedOrder" :href="formatRoute({ companyId, view: 'orders' })" :class="[button, 'mb-3 inline-block']"
          data-test="orders-open-all">{{ t("ordersOpenAll") }}</a>
        <form v-else ref="orderFilters" class="clear-both pt-2 mb-3 flex flex-wrap items-end gap-2" @submit.prevent="searchOrders()">
          <label class="basis-full grow sm:basis-52"><span>{{ t("ordersSearchLabel") }}</span>
            <input v-model="orderQuery" :readonly="actionsBlocked" maxlength="60" autocomplete="off" :class="input" data-test="orders-search" />
          </label>
          <label class="basis-full sm:basis-60"><span>{{ t("ordersFilterStatus") }}</span>
            <select :value="selectedOrderStatus" :disabled="actionsBlocked" :class="input" data-test="orders-status" @change="filterOrderStatus">
              <option value="">{{ t("ordersAllStatuses") }}</option>
              <option value="waiting">{{ t("reportOpenOrders") }}</option>
              <option v-for="(label, status) in STATUS" :key="status" :value="status">{{ t(label) }}</option>
            </select>
          </label>
          <button type="submit" :class="[button, 'border border-slate-500 px-3']" :disabled="actionsBlocked || !orderQuery.trim()" data-test="orders-search-submit">{{ t("ordersSearch") }}</button>
          <button v-if="orderQuery || appliedOrderQuery" type="button" :class="[button, 'border border-slate-500 px-3']" :disabled="actionsBlocked" data-test="orders-search-clear" @click="searchOrders(true)">{{ t("ordersSearchClear") }}</button>
        </form>
        <p aria-live="polite" aria-atomic="true" class="mb-3 text-sm" data-test="orders-range">
          <span v-if="orders.length">{{ orderRange }}</span>
          <span v-else data-test="orders-empty">{{ t(pinnedOrder ? "ordersLinkedMissing" : appliedOrderStatus ? "ordersFilterEmpty" : appliedOrderQuery ? "ordersSearchEmpty" : "ordersEmpty") }}</span>
        </p>
        <p v-if="returnStorageError" role="alert" data-test="return-receipt-storage">{{ t(returnSettled ? "returnReceiptCleanup" : "returnReceiptStorage") }}</p>
        <div v-if="pendingReturn" class="my-2 space-y-2" data-test="return-receipt-pending">
          <p v-if="!returnSettled" role="status">{{ t("returnReceiptPending") }} <bdi>{{ pendingReturn.orderLabel }}</bdi><template v-if="pendingReturn.delivery"> · <bdi>{{ pendingReturn.delivery }}</bdi></template></p>
          <button type="button" :class="button" :disabled="actionsBlocked" data-test="return-receipt-retry" @click="retryReturnReceipt">
            {{ t(returnSettled ? "quoteRetryCleanup" : "returnReceiptRetry") }}
          </button>
        </div>
        <p v-if="receivedReturn" role="status" data-test="return-receipt-confirmed">{{ t("returnReceiptSaved") }}
          <bdi>{{ receivedReturn.orderLabel }}</bdi> · <bdi>{{ receivedReturn.voucher }}</bdi>
        </p>
        <div v-if="inspectionStorageProblem" role="alert" class="my-2 space-y-2" data-test="return-inspection-storage">
          <p>{{ t(pendingInspection ? "returnInspectionStorageCleanup" : "returnInspectionStorageBlocked") }}</p>
          <button v-if="!pendingInspection" type="button" :class="button" :disabled="busy"
            data-test="return-inspection-storage-recheck" @click="recheckInspectionStorage">{{ t("retry") }}</button>
        </div>
        <div v-if="pendingInspection" class="my-2 space-y-2" data-test="return-inspection-pending">
          <p role="status">{{ t(inspectionReadState === "quarantined" ? "returnInspectionStillQuarantined" : "returnInspectionUnconfirmed") }}
            <bdi>{{ pendingInspection.delivery_return }}</bdi>
          </p>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked" data-test="return-inspection-recheck" @click="checkReturnInspection">
            {{ t("returnInspectionCheck") }}
          </button>
        </div>
        <p v-if="inspectionEvidence" role="status" class="my-2" data-test="return-inspection-recorded">
          {{ t("returnInspectionRecorded") }} <bdi>{{ inspectionEvidence.voucher }}</bdi> · {{ t(inspectionEvidence.result.disposition === "restock" ? "returnRestocked" : "returnScrapped") }}
          <template v-if="inspectionEvidence.result.stock_entry"> · {{ t("returnInspectionStockEntry") }} <bdi>{{ inspectionEvidence.result.stock_entry }}</bdi></template>
          <template v-if="inspectionEvidence.result.credit_note"> · {{ t("creditNote") }} <bdi>{{ inspectionEvidence.result.credit_note }}</bdi></template>
        </p>
        <div v-if="pendingTrackedCompletion && !busy" class="mt-2 space-y-2" data-test="build-serial-pending">
          <p role="status">{{ t("buildSerialPending") }} <bdi>{{ pendingTrackedCompletion.request.device_serial }}</bdi></p>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked"
            @click="retryTrackedCompletion" data-test="build-serial-retry">{{ t("buildSerialRetry") }}</button>
        </div>
        <p v-if="confirmationStorageIssue" role="alert" data-test="order-confirm-storage">{{ t("orderConfirmStorage") }}</p>
        <div v-for="hold in pendingConfirmations" :key="hold.target.orderId" data-test="order-confirm-pending" class="my-2 space-y-2">
          <p role="status">{{ t(hold.shortage ? "orderConfirmShortageRead" : "orderConfirmUnconfirmed") }} <bdi>{{ hold.target.orderReference }}</bdi></p>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked"
            data-test="order-confirm-check" @click="checkConfirmation(hold.target)">{{ t("orderConfirmCheck") }}</button>
        </div>
        <p v-if="confirmationEvidence" role="status" class="my-2" data-test="order-confirm-readback">
          <bdi>{{ confirmationEvidence.target.orderReference }}</bdi> · {{ t("orderConfirmRecorded") }} <bdi>{{ confirmationEvidence.salesOrder }}</bdi>
        </p>
        <p v-if="cancellationStorageWarning" role="alert" data-test="order-cancel-storage">{{ t("orderCancelStorage") }}</p>
        <div v-for="target in pendingCancellations" :key="target.orderId" data-test="order-cancel-pending" class="my-2 space-y-2">
          <p role="status">{{ t(checkedUnresolved.has(target.orderId) ? "orderCancelStillUnconfirmed" : "orderCancelUnconfirmed") }}
            <bdi>{{ target.orderReference }}</bdi>
          </p>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked"
            data-test="order-cancel-check" @click="checkCancellation(target)">{{ t("orderCancelCheck") }}</button>
        </div>
        <p v-if="cancellationEvidence" role="status" data-test="order-cancel-readback" class="my-2">
          <bdi>{{ cancellationEvidence.target.orderReference }}</bdi> ·
          {{ t(cancellationEvidence.status === "cancelled" ? "orderCancelObserved" : "orderCancelStagingObserved") }}
        </p>
        <ul class="space-y-3">
          <li v-for="o in orders" :key="o.order_id" class="rounded border border-slate-300 p-3 text-sm dark:border-slate-600" data-test="order">
            <fieldset :disabled="heldCancellations.has(o.order_id) || confirmationHolds.has(o.order_id)" class="min-w-0">
            <div class="flex flex-wrap items-center gap-3">
              <bdi dir="ltr" class="code font-semibold" data-test="order-ref">{{ orderLabel(o) }}</bdi>
              <bdi v-if="o.display_code && publicReference(o.external_order_id) && o.external_order_id !== o.display_code" class="code" data-test="order-external">{{ o.external_order_id }}</bdi>
              <span v-if="o.order_source"><strong>{{ t(o.order_source) }}</strong> · {{ o.recipient_name }} <bdi>{{ o.customer_phone }}</bdi> · {{ o.currency }} {{ o.notes }}</span>
              <span>{{ o.seller_account }} · {{ o.marketplace }}</span>
              <span class="font-medium" :data-status="o.status" data-test="order-status">{{ MARK[o.status] }}{{ t(STATUS[o.status] ?? "statusImported") }}</span>
              <PaymentSummary v-if="o.status !== 'cancelled'" :balance="o" />
              <div class="ms-auto flex flex-wrap gap-2" data-test="order-actions">
                <WhatsAppShare v-if="o.status === 'confirmed' || (o.status === 'picked' && o.build?.status === 'completed' && o.ready_for_pickup)"
                  :disabled="actionsBlocked" :phone="o.customer_phone" :summary="orderSummary(o)" />
                <button v-if="o.status === 'imported' || o.status === 'shortage'" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || confirmationStorageIssue" data-test="order-confirm" @click="confirm(o)">{{ t("orderConfirm") }}</button>
                <button v-if="o.status === 'assembling' && o.build?.status === 'picked'" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingTrackedCompletion || buildSerialForm?.orderId === o.order_id" data-test="build-complete" @click="completeBuild(o)">{{ t("buildComplete") }}</button>
                <button v-if="o.status === 'dispatched' && !o.sales_invoice && !o.shipments?.length" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingInvoiceIssue" data-test="invoice-issue" @click="beginInvoice(o)">{{ t("invoiceIssue") }}</button>
                <button v-if="['confirmed', 'picking'].includes(o.status)" type="button" :class="[button, 'me-1 bg-blue-700 text-white']" :disabled="actionsBlocked || pickNeedsReview(o.order_id)" data-test="order-pick" @click="pick(o)">{{ t(o.status === "picking" ? "orderReviewRemainingPick" : "orderPick") }}</button>
                <button v-if="o.status === 'picked'" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingShipment" data-test="order-dispatch" @click="dispatch(o)">{{ t("orderDispatch") }}</button>
                <button v-if="o.status === 'partially_dispatched'" type="button" :class="[button, 'me-1 border border-slate-500']" :disabled="actionsBlocked || !!pendingShipment" :aria-expanded="dispatchSelection?.orderId === o.order_id" data-test="shipment-dispatch-remaining" @click="chooseShipment(o, true)">{{ t("shipmentDispatchRemaining") }}</button>
                <button v-if="o.status === 'return_pending'" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked" data-test="order-return" @click="giveBack(o)">{{ t("orderConfirmReturn") }}</button>
                <button v-if="o.status === 'dispatched' && billableShipments(o).length" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingInvoiceIssue" data-test="shipment-invoice" @click="chooseInvoice(o)">{{ t("invoiceIssue") }}</button>
                <ActionDropdown :label="t('orderDocuments')" test="order-documents">
                  <button v-if="o.status === 'assembling'" type="button" :disabled="actionsBlocked" data-test="build-print" @click="printParts(o)">{{ t("buildPrint") }}</button>
                  <button v-if="['confirmed', 'picking', 'picked', 'return_pending', 'partially_dispatched', 'dispatched'].includes(o.status)" type="button" :disabled="actionsBlocked" data-test="order-print-picklist" @click="print(o, 'pick_list')">{{ t("orderPrintPickList") }}</button>
                  <button v-if="o.sales_invoice && o.status === 'dispatched'" type="button" :disabled="actionsBlocked" data-test="invoice-show" @click="showInvoice(o)">{{ t("invoiceShow") }}</button>
                  <button v-if="o.sales_invoice" type="button" :disabled="actionsBlocked" data-test="invoice-print" @click="printInvoice(o)">{{ t("invoicePrint") }}</button>
                  <button v-if="o.status === 'dispatched' && !o.shipments?.length" type="button" :disabled="actionsBlocked" data-test="order-print-delivery" @click="print(o, 'delivery_note')">{{ t("orderPrintDelivery") }}</button>
                  <button v-if="o.status === 'dispatched' && !o.shipments?.length" type="button" :aria-expanded="carrierTarget === o.order_id" @click="carrierTarget = carrierTarget === o.order_id ? '' : o.order_id">{{ t("carrierLabel") }}</button>
                  <button v-if="['confirmed', 'picking'].includes(o.status)" type="button" :disabled="actionsBlocked" :aria-busy="loadingPickOrder === o.order_id" :aria-expanded="picklist?.order_id === o.order_id" data-test="order-picklist" @click="showPickList(o)">{{ t("orderPickList") }}</button>
                  <section v-for="shipment in o.shipments" :key="shipment.shipment_id" data-test="shipment-actions">
                    <h4 class="code">{{ shipment.delivery_note }}</h4>
                    <button type="button" :disabled="actionsBlocked" @click="print(o, 'delivery_note', shipment.shipment_id)">{{ t("orderPrintDelivery") }}</button>
                    <button v-if="shipment.status === 'dispatched'" type="button" :aria-expanded="carrierTarget === shipment.shipment_id" @click="carrierTarget = carrierTarget === shipment.shipment_id ? '' : shipment.shipment_id">{{ t("carrierLabel") }}</button>
                    <template v-if="shipment.sales_invoice">
                      <button type="button" :disabled="actionsBlocked" @click="showInvoice(o, shipment.shipment_id)">{{ t("invoiceShow") }}</button>
                      <button type="button" :disabled="actionsBlocked" @click="printInvoice(o, shipment.shipment_id)">{{ t("invoicePrint") }}</button>
                    </template>
                  </section>
                </ActionDropdown>
                <ActionDropdown :label="t('orderMore')" test="order-more" :upper-boundary="orderFilters">
                  <button v-if="o.payment_status && o.payment_status !== 'paid' && !['cancelled', 'return_pending', 'return_inspection', 'returned'].includes(o.status)" type="button" :disabled="actionsBlocked" data-test="payment-open" @click="paymentOrder = o">{{ t("payAction") }}</button>
                  <button v-if="['imported', 'shortage'].includes(o.status)" type="button" :disabled="actionsBlocked" data-test="order-assemble" @click="assemble(o)">{{ t("orderAssemble") }}</button>
                  <button v-if="o.work_order" type="button"
                    :aria-expanded="inspectionTarget === o.order_id" data-test="assembly-inspection-open"
                    @click="inspectionTarget = inspectionTarget === o.order_id ? '' : o.order_id">{{ t("buildInspectionTitle") }}</button>
                  <button v-if="!o.shipments?.length && ['dispatched', 'partially_returned'].includes(o.status)" type="button" :disabled="returnBlocked" data-test="shipment-return" @click="receiveWholeReturn(o)">{{ t(o.status === 'partially_returned' ? "returnRemaining" : "shipmentReturn") }}</button>
                  <button v-if="o.sales_invoice && ['dispatched', 'partially_returned'].includes(o.status)" type="button" :disabled="returnBlocked" data-test="return-select-lines" :aria-expanded="returnSelectionIsOpen(o)" @click="showReturnSelection(o)">{{ t("returnSelectLines") }}</button>
                  <button v-if="o.delivery_return" type="button" :disabled="actionsBlocked" :aria-expanded="historyIsOpen(o)" @click="showReturnHistory(o)">{{ t("returnHistory") }}</button>
                  <button v-if="o.channel === 'direct'" type="button" :disabled="actionsBlocked" :aria-expanded="portalReturns?.orderId === o.order_id" @click="showPortalReturns(o)">{{ t("portalCustomerReturns") }}</button>
                  <button v-if="['picked', 'partially_dispatched'].includes(o.status)" type="button" :disabled="actionsBlocked || !!pendingShipment" data-test="shipment-select" @click="chooseShipment(o)">{{ t("shipmentSelect") }}</button>
                  <button v-if="['imported', 'shortage', 'confirmed', 'picking', 'picked'].includes(o.status)" type="button" :disabled="actionsBlocked || cancellationStorageWarning" data-test="order-cancel" @click="cancel(o)">{{ t("orderCancel") }}</button>
                  <section v-for="shipment in o.shipments" :key="shipment.shipment_id" data-test="shipment-actions">
                    <h4 class="code">{{ shipment.delivery_note }}</h4>
                    <button v-if="o.status !== 'dispatched' && !shipment.sales_invoice && shipment.status === 'dispatched'" type="button" :disabled="actionsBlocked || !!pendingInvoiceIssue" @click="beginInvoice(o, shipment)">{{ t("invoiceIssue") }}</button>
                    <template v-if="['dispatched', 'partially_returned'].includes(shipment.status)">
                      <button type="button" :disabled="returnBlocked" @click="receiveWholeReturn(o, shipment)">{{ t(shipment.status === 'partially_returned' ? "returnRemaining" : "shipmentReturn") }}</button>
                      <button v-if="shipment.sales_invoice" type="button" :disabled="returnBlocked" :aria-expanded="returnSelectionIsOpen(o, shipment)" @click="showReturnSelection(o, shipment)">{{ t("returnSelectLines") }}</button>
                    </template>
                    <button v-if="shipment.delivery_return" type="button" :disabled="actionsBlocked" :aria-expanded="historyIsOpen(o, shipment)" @click="showReturnHistory(o, shipment)">{{ t("returnHistory") }}</button>
                  </section>
                </ActionDropdown>
              </div>
            </div>
            <ul class="mt-2">
              <li v-for="(l, index) in o.lines" :key="index"><span class="code">{{ l.seller_sku }}</span> × {{ l.quantity }}</li>
            </ul>
            <p v-if="!o.shipments?.length && needsPrebillingReturnGuidance(o)"
              class="mt-2 text-sm text-amber-900 dark:text-amber-200" data-test="prebilling-return-guidance">
              {{ t("prebillingReturnGuidance") }}
            </p>
            <p v-if="o.marketplace_hold" class="mt-2 text-sm text-amber-900 dark:text-amber-200" data-test="marketplace-hold">{{ t("errors.marketplace_hold") }} {{ o.marketplace_hold }}</p>
            <section v-if="portalReturns?.orderId === o.order_id" class="mt-2 space-y-2">
              <p v-if="!portalReturns.rows.length">{{ t("portalNoRequests") }}</p>
              <div v-for="entry in portalReturns.rows" :key="entry.name" class="rounded border border-slate-300 p-2 dark:border-slate-600">
                <p><span class="code">{{ entry.delivery_note }}</span> · {{ t("portalReturnStatus." + entry.status) }}</p>
                <p class="break-words">{{ entry.reason }}</p>
                <template v-if="entry.status === 'requested'">
                  <button type="button" :class="[button, 'me-1 border border-slate-500']" :disabled="actionsBlocked" @click="decidePortalReturn(o, entry, 'authorized')">{{ t("portalAuthorize") }}</button>
                  <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked" @click="decidePortalReturn(o, entry, 'rejected')">{{ t("portalReject") }}</button>
                </template>
              </div>
            </section>
            <p v-if="finishedSerial?.orderId === o.order_id" role="status" class="mt-2" data-test="build-serial-confirmed">
              {{ t("buildSerialConfirmed") }} <bdi>{{ finishedSerial.serial }}</bdi>
            </p>
            <form v-if="buildSerialForm?.orderId === o.order_id && o.status === 'assembling'" class="mt-2 space-y-2"
              @submit.prevent="confirmBuildSerial(o)" data-test="build-serial-form">
              <fieldset :disabled="actionsBlocked || !!pendingTrackedCompletion">
                <label>{{ t("buildSerialScan") }}
                  <input v-model.trim="buildSerialForm.serial" :class="input" dir="ltr" autocomplete="off" maxlength="80" required data-test="build-serial-value">
                </label>
                <p v-if="buildSerialStorageError" role="alert" class="text-red-900 dark:text-red-300" data-test="build-serial-storage-error">{{ t("buildSerialStorageError") }}</p>
                <button :class="[button, 'me-2 border border-slate-500']" :disabled="!validBuildSerial" data-test="build-serial-confirm">{{ t("buildComplete") }}</button>
                <button type="button" :class="[button, 'border border-slate-500']" @click="buildSerialForm = null">{{ t("cancel") }}</button>
              </fieldset>
            </form>
            <div v-if="error && o.work_order && inlineDispatchInspectionOrder === o.order_id" class="mt-2 space-y-2 rounded border border-red-600 p-3">
              <p role="alert" class="text-red-900 dark:text-red-300" data-test="assembly-dispatch-block">{{ t("errors." + error.code) }}</p>
              <button type="button" :class="[button, 'border border-slate-500']" data-test="assembly-dispatch-review"
                v-if="inspectionTarget !== o.order_id" @click="reviewDispatchInspection(o.order_id, $event)">{{ t("buildInspectionTitle") }}</button>
            </div>
            <OrderFulfillmentPreview v-if="showFulfillmentPreview(o)" :company-id="companyId" :order-id="o.order_id"
              :enabled="!actionsBlocked && !heldCancellations.has(o.order_id) && !confirmationHolds.has(o.order_id)"
              :active-order-id="fulfillmentPreviewOrder" :revision="fulfillmentPreviewRevision"
              @opened="fulfillmentPreviewOrder = $event" @session-changed="emit('session-changed', $event)" />
            <AssemblyInspectionStatus @changed="retryLoad()" v-if="o.work_order && inspectionTarget === o.order_id"
              :key="companyId + ':' + o.order_id" :company-id="companyId" :order-id="o.order_id" />
            <CarrierLabel v-if="!refreshError && carrierTarget === o.order_id" :company-id="companyId" :order-id="o.order_id" :input="input" :button="button" />
            <form v-if="dispatchSelection?.orderId === o.order_id && ['picked', 'partially_dispatched'].includes(o.status)" class="mt-3 space-y-2" data-test="shipment-quantities" @submit.prevent="submitSelectedShipment(o)">
              <label v-for="line in dispatchSelection.lines" :key="line.item_code" class="flex flex-wrap items-center gap-2">
                <span><bdi dir="ltr">{{ line.sku }}</bdi> · {{ t("shipmentMaximum") }} {{ shipmentLimit(line.quantity) }}</span>
                <input v-model="line.selected" :class="[input, 'max-w-24']" type="text" inputmode="numeric" dir="ltr"
                  :aria-invalid="shipmentUnitQuantity(line.selected, line.quantity) === null"
                  required data-test="shipment-line-quantity">
                <span v-if="shipmentUnitQuantity(line.selected, line.quantity) === null" class="text-sm text-red-800 dark:text-red-300">
                  {{ t("pickInvalidQuantity", { maximum: shipmentLimit(line.quantity) }) }}
                </span>
              </label>
              <button :class="[button, 'me-2 bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingShipment || !selectedShipmentLines?.length">{{ t("orderDispatch") }}</button>
              <button type="button" :class="[button, 'border border-slate-500']" @click="dispatchSelection = null">{{ t("cancel") }}</button>
            </form>
            <div v-if="invoiceChoice === o.order_id" class="mt-2 flex flex-wrap items-center gap-2" data-test="invoice-choice">
              {{ t("chooseShipment") }}
              <button v-for="shipment in billableShipments(o)" :key="shipment.shipment_id" type="button" class="action code"
                :disabled="actionsBlocked || !!pendingInvoiceIssue" @click="beginInvoice(o, shipment)">{{ shipment.delivery_note }}</button>
            </div>
            <ul v-if="o.shipments?.length" class="mt-3 space-y-2">
              <li v-for="shipment in o.shipments" :key="shipment.shipment_id" class="rounded border border-slate-300 p-2 dark:border-slate-600" data-test="order-shipment">
                <p><span class="code">{{ shipment.delivery_note }}</span> · {{ t(STATUS[shipment.status] ?? "statusDispatched") }} · {{ shipment.lines.map((line) => line.sku + " × " + line.quantity).join(", ") }}</p>
                <p v-if="needsPrebillingReturnGuidance(shipment)" class="mt-2 text-sm text-amber-900 dark:text-amber-200"
                  data-test="prebilling-return-guidance">{{ t("prebillingReturnGuidance") }}</p>
                <CarrierLabel v-if="!refreshError && carrierTarget === shipment.shipment_id" :company-id="companyId" :order-id="o.order_id" :shipment-id="shipment.shipment_id" :input="input" :button="button" />
              </li>
            </ul>
            <form v-if="billingReview?.orderId === o.order_id" class="mt-3 grid gap-2 sm:grid-cols-2" @submit.prevent="confirmInvoice(o, billingReview!.details)">
              <p v-if="billingReview.shipment" class="code sm:col-span-2">{{ billingReview.shipment.delivery_note }}</p>
              <label>{{ t("billingName") }}<input v-model="billingReview.details.name" maxlength="140" :class="input" required></label>
              <label>{{ t("billingCountry") }}<input v-model="billingReview.details.country" minlength="2" maxlength="2" :class="input" required></label>
              <label>{{ t("billingBuyerType") }}
                <select v-model="billingReview.details.buyer_type" :class="input">
                  <option value="b2c">{{ t("billingConsumer") }}</option>
                  <option value="b2b">{{ t("billingBusiness") }}</option>
                </select>
              </label>
              <template v-if="billingReview.details.buyer_type === 'b2b'">
                <label>{{ t("billingVatId") }}<input v-model="billingReview.details.vat_id" maxlength="25" :class="input"></label>
                <label>{{ t("billingVerification") }}<input v-model="billingReview.details.verification_reference" maxlength="140" :class="input"></label>
              </template>
              <div class="flex gap-2">
                <button :class="[button, 'bg-blue-700 text-white']" :disabled="actionsBlocked || !!pendingInvoiceIssue">{{ t("invoiceIssue") }}</button>
                <button type="button" :class="[button, 'border border-slate-500']" @click="billingReview = null">{{ t("cancel") }}</button>
              </div>
            </form>
            <form v-if="returnSelection?.orderId === o.order_id" class="mt-3 space-y-2" data-test="return-quantities" @submit.prevent="submitReturnSelection(o)">
              <p v-if="returnSelection.shipment" class="code">{{ returnSelection.shipment.delivery_note }}</p>
              <fieldset v-for="line in returnSelection.lines" :key="line.item_code" class="rounded border border-slate-300 p-2 dark:border-slate-600">
                <legend class="px-1"><bdi dir="ltr">{{ line.sku }}</bdi> · {{ t("returnMaximum") }} {{ line.quantity }}</legend>
                <div v-if="line.tracking === 'serial'" class="flex max-h-40 flex-wrap gap-2 overflow-auto">
                  <label v-for="serial in line.serial_numbers" :key="serial" class="flex min-h-11 items-center gap-2 px-2">
                    <input v-model="line.selectedSerials" :value="serial" type="checkbox">
                    <span class="code">{{ serial }}</span>
                  </label>
                </div>
                <div v-else-if="line.tracking === 'batch'" class="flex flex-wrap gap-2">
                  <label v-for="lot in line.batches" :key="lot.batch_id">
                    <span class="code">{{ lot.batch_number }}</span> · {{ t("returnMaximum") }} {{ lot.quantity }}
                    <input v-model="line.lotQuantities[lot.batch_id]" :class="[input, 'max-w-24']" type="text" inputmode="numeric"
                      dir="ltr" placeholder="0" :aria-invalid="returnLotQuantity(line.lotQuantities[lot.batch_id], lot.quantity) === null"
                      data-test="return-lot-quantity">
                  </label>
                </div>
                <label v-else>{{ t("quantity") }} <input v-model="line.selected" :class="[input, 'max-w-24']"
                  type="text" inputmode="numeric" dir="ltr" :aria-invalid="shipmentUnitQuantity(line.selected, line.quantity) === null"
                  required data-test="return-line-quantity"></label>
                <SerialLookup v-if="line.selectedSerials.length" :company="companyId" :scanned="line.selectedSerials.at(-1)" />
              </fieldset>
              <p v-if="selectedReturnLines === null" class="text-sm text-red-800 dark:text-red-300">{{ t("returnInvalidSelection") }}</p>
              <button :class="[button, 'me-2 bg-blue-700 text-white']" :disabled="returnBlocked || !selectedReturnLines?.length"
                data-test="return-selected-submit">{{ t("shipmentReturn") }}</button>
              <button type="button" :class="[button, 'border border-slate-500']" @click="returnSelection = null">{{ t("cancel") }}</button>
            </form>
            <template v-for="shipment in (o.shipments?.length ? o.shipments : [undefined])" :key="shipment?.shipment_id ?? o.order_id">
            <div v-if="(shipment?.status ?? o.status) === 'return_inspection'" class="mt-2 flex flex-wrap items-end gap-2">
              <span v-if="shipment" class="code">{{ shipment.delivery_return }}</span>
              <label>
                {{ t("returnRestockShelf") }}
                <select v-model="selectedReturnShelf[shipment?.shipment_id ?? o.order_id]" :class="input" data-test="return-shelf">
                  <option value="">{{ t("shelfPlaceholder") }}</option>
                  <option v-for="shelf in returnShelves ?? []" :key="shelf.location_id" :value="shelf.location_id">
                    {{ shelf.warehouse_name }} · {{ shelf.location_code }}
                  </option>
                </select>
              </label>
              <button type="button" :class="[button, 'border border-slate-500']" :disabled="inspectionBlocked || !selectedReturnShelf[shipment?.shipment_id ?? o.order_id]" data-test="return-restock" @click="inspectReturn(o, 'restock', shipment)">{{ t("returnRestock") }}</button>
              <button type="button" :class="[button, 'border border-slate-500']" :disabled="inspectionBlocked" data-test="return-scrap" @click="inspectReturn(o, 'scrap', shipment)">{{ t("returnScrap") }}</button>
            </div>
            </template>
            <ul v-if="returnHistory?.orderId === o.order_id" class="mt-2 space-y-2" data-test="return-history">
              <li v-for="entry in returnHistory.rows" :key="entry.delivery_return" class="rounded border border-slate-300 p-2 dark:border-slate-600">
                <p><span class="code">{{ entry.delivery_return }}</span> · {{ displayDate(entry.posting_date) }} · {{ t(entry.disposition === "restock" ? "returnRestocked" : entry.disposition === "scrap" ? "returnScrapped" : "statusReturnInspection") }}</p>
                <p>{{ entry.lines.map((line) => line.sku + " × " + line.quantity).join(", ") }}</p>
                <div v-for="(line, index) in entry.lines" :key="index" class="break-words">
                  <p v-if="line.serial_numbers?.length">{{ t("trackingSerialNumber") }} · <span class="code">{{ line.serial_numbers.join(", ") }}</span></p>
                  <p v-if="line.batch_numbers?.length">{{ t("trackingBatchNumber") }} · <span class="code">{{ line.batch_numbers.join(", ") }}</span></p>
                </div>
                <p v-if="entry.credit_note">{{ t("creditNote") }} <span class="code">{{ entry.credit_note }}</span></p>
              </li>
            </ul>
            <AssignedPickHandoff
              v-if="assignedReferenceIssuance && o.status === 'confirmed' && picklist?.order_id === o.order_id"
              :company-id="companyId" :order-id="o.order_id" :login="userLogin" :blocked="actionsBlocked"
              @session-changed="emit('session-changed', $event)" />
            <table v-if="picklist?.order_id === o.order_id" class="mt-2 text-sm" data-test="picklist">
              <tr v-for="l in picklist.lines" :key="lineKey(l)"><td class="pe-3"><span class="code">{{ l.location_code }}</span></td><td class="pe-3"><span class="code">{{ l.sku }}</span></td><td class="pe-3">{{ l.name }}</td><td>× {{ l.quantity }}</td>
                <td class="ps-3">
                  <label v-if="l.requires_serials">{{ t("pickScanSerials") }}
                    <textarea dir="ltr" v-model="collectSerials[lineKey(l)]" rows="2" :class="input" :aria-invalid="invalidCollected(l)" data-test="pick-scan-serials"></textarea>
                    <span>{{ scans(l).length }} / {{ l.quantity }}</span>
                  </label>
                  <label v-else>{{ t("orderCollected") }} <input v-model="collect[lineKey(l)]" type="text" inputmode="numeric" dir="ltr" :aria-invalid="invalidCollected(l)" class="ms-1 min-h-11 w-20 rounded border border-slate-500 bg-white px-2 dark:bg-slate-800" data-test="collect-qty" /></label>
                  <p v-if="invalidCollected(l)" class="text-sm text-red-800 dark:text-red-300">
                    {{ t(l.requires_serials ? "pickInvalidSerials" : "pickInvalidQuantity", { maximum: l.quantity }) }}
                  </p>
                </td></tr>
            </table>
            <p v-if="picklist?.order_id === o.order_id && !hasCollected" class="mt-2 text-sm">{{ t("pickAtLeastOne") }}</p>
            <button v-if="picklist?.order_id === o.order_id" type="button" :class="[button, 'mt-2 bg-blue-700 text-white']" :disabled="actionsBlocked || !canConfirmCollected" data-test="pick-collected" @click="pickCollected(o)">{{ t("orderConfirmCollected") }}</button>
            <div v-if="invoicePanel?.order_id === o.order_id" class="mt-2 text-sm" data-test="invoice-panel">
              <PaymentSummary :balance="invoicePanel.data" />
              <p><span v-if="invoicePanel.shipmentId" class="code">{{ invoicePanel.data.delivery_note }} · </span><span class="code" data-test="invoice-number">{{ invoicePanel.data.invoice }}</span> · <bdi dir="ltr">{{ invoicePanel.data.total }} {{ invoicePanel.data.currency }}</bdi>
              <bdi v-if="invoicePanel.data.base_currency && invoicePanel.data.base_currency!==invoicePanel.data.currency"> × {{ invoicePanel.data.exchange_rate }} = {{ invoicePanel.data.base_total }} {{ invoicePanel.data.base_currency }}</bdi> · <span role="status" data-test="invoice-sync" :class="{ 'inline-block rounded-full bg-red-100 px-3 py-1 font-semibold text-red-900 dark:bg-red-950 dark:text-red-200': failureReason }">{{ failureReason ? t("transferFailed") : t("sync." + invoicePanel.data.synchronization.status) }}</span></p>
              <p v-if="invoicePanel.data.billing">{{ invoicePanel.data.billing.name }} · {{ invoicePanel.data.billing.country }} · {{ t("billingTax") }} {{ invoicePanel.data.tax_total }} {{ invoicePanel.data.currency }}</p>
              <p v-if="invoicePanel.data.synchronization.external_reference" data-test="invoice-external">{{ t("syncReference") }}: {{ invoicePanel.data.synchronization.external_reference }}</p>
              <button type="button" :class="[button, 'mt-1 border border-slate-500']" :disabled="actionsBlocked" data-test="transfer-refresh" @click="refreshInvoiceStatus">{{ t("syncRefresh") }}</button>
              <p v-if="invoiceStatusUnverified" role="alert" data-test="transfer-unverified">
                {{ t("syncStateUnverified") }}
              </p>
              <div v-if="!['DATEV','generic'].includes(invoicePanel.data.synchronization.destination) && ['pending', 'needs_reconciliation'].includes(invoicePanel.data.synchronization.status)" class="mt-1">
                <template v-if="invoicePanel.data.synchronization.status === 'needs_reconciliation'">
                  <label class="me-2">{{ t("syncEarlier") }}
                    <select v-model="earlier" :class="input" data-test="transfer-earlier"><option disabled value="">{{ t("syncChooseOutcome") }}</option><option value="not_posted">{{ t("syncNotPosted") }}</option><option value="posted">{{ t("syncPosted") }}</option></select>
                  </label>
                  <input v-if="earlier === 'posted'" v-model="earlierRef" :class="input" :aria-label="t('syncReference')" :placeholder="t('syncReference')" data-test="transfer-reference" />
                </template>
                <p v-if="failureReason" role="alert" class="my-2 text-red-800 dark:text-red-200" data-test="transfer-failure">{{ failureReason }}</p>
                <button type="button" :class="[button, 'ms-1 border border-slate-500']" :disabled="actionsBlocked || !canRetryTransfer" data-test="transfer-retry" @click="retryTransfer">{{ t("syncRetry") }}</button>
              </div>
              <div v-for="(line, index) in invoicePanel.data.lines" :key="index">
                <p><bdi dir="ltr">{{ line.quantity }} × {{ line.rate }} = {{ line.amount }}</bdi></p>
                <p v-if="line.serial_numbers?.length" class="break-words">{{ t("trackingSerialNumber") }} · <span class="code">{{ line.serial_numbers.join(", ") }}</span></p>
                <p v-if="line.batch_numbers?.length" class="break-words">{{ t("trackingBatchNumber") }} · <span class="code">{{ line.batch_numbers.join(", ") }}</span></p>
              </div>
            </div>
            <p v-if="o.status === 'returned' && o.credit_note" class="mt-2 text-sm" data-test="credit-note">{{ t("creditNote") }}: <span class="code">{{ o.credit_note }}</span></p>
            <BuildExceptions v-if="o.build && (o.status === 'assembling' || o.build.failures.length || o.build.finished_serials?.length)"
              :key="o.build.work_order + o.build.status + o.build.failures.length" :company-id="companyId" :build="o.build" :busy="actionsBlocked" :run="run" />
            <div v-if="buildShort[o.order_id]?.length && ['imported', 'shortage'].includes(o.status)" role="status" class="mt-2 text-sm" data-test="build-short">
              {{ t("buildShort") }}
              <p v-for="s in buildShort[o.order_id]" :key="s.item_code"><bdi dir="ltr">{{ s.item_code }} × {{ s.missing }}</bdi></p>
            </div>
            <p v-if="['confirmed', 'picking'].includes(o.status) && pickNeedsReview(o.order_id)" role="status"
              class="mt-2 text-sm" data-test="pick-result-unconfirmed">{{ t("pickResultUnconfirmed") }}</p>
            <p v-for="(l, index) in picklist?.order_id === o.order_id ? picklist.picked : []" :key="index" class="mt-1 text-sm" data-test="picked-line">✓ {{ t("orderInStaging") }}: <span class="code">{{ l.sku }}</span> × {{ l.quantity }}</p>
            <p v-for="s in o.shortages" :key="s.seller_sku" class="mt-1 text-red-900 dark:text-red-300" data-test="order-shortage">! {{ t("orderMissing") }}: <span class="code">{{ s.seller_sku }}</span> × {{ s.missing }}</p>
            </fieldset>
          </li>
        </ul>
        <nav v-if="lastOrderPage > 1" :aria-label="t('ordersTitle')" class="mt-4 flex flex-wrap items-center gap-3">
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked || orderPage <= 1" data-test="orders-prev" @click="retryLoad(orderPage - 1)">{{ t("reportPrevious") }}</button>
          <span data-test="orders-page">{{ t("ordersPage", { page: orderPage, pages: lastOrderPage }) }}</span>
          <button type="button" :class="[button, 'border border-slate-500']" :disabled="actionsBlocked || orderPage >= lastOrderPage" data-test="orders-next" @click="retryLoad(orderPage + 1)">{{ t("reportNext") }}</button>
        </nav>
      </div>
    </template>
    <p v-else-if="loaded" data-test="orders-denied">{{ t("noOrdersAccess") }}</p>
  </section>
</template>

<style scoped>
@media (max-width: 640px) {
  .order-tabs button.action {
    flex: 1 0 auto;
    padding-inline: .5rem;
    font-size: .85rem;
  }
}
</style>
