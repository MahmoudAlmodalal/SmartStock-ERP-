<script setup lang="ts">
import LabelButton from "./LabelButton.vue";
import { canViewProfit, profitAccess } from "./profit";
import { computed, provide, onBeforeUnmount, nextTick, onMounted, ref, watch } from "vue";
import {
  api, ApiError, type Balance, type Context, type Location, type Movement,
  type Product, type ReceiptRequest, type ReceiptResult,
} from "./api";
import { applyLocale, unitLabel, dateFormat, LOCALES, locale, movementQuantityFormat, movementTimeLabel, numberFormat, siteTimezone, t, type Locale } from "./i18n";
import ReceiptPricing from "./ReceiptPricing.vue";
import SerialInput from "./SerialInput.vue";
import SerialLookup from "./SerialLookup.vue";
import PCBuilder from "./PCBuilder.vue";
import AssignedFulfillment from "./AssignedFulfillment.vue";
import type { ReceiptCost } from "./api";
import Delivery from "./Delivery.vue";
import AssignedPickPreview from "./AssignedPickPreview.vue";
import Inbox from "./Inbox.vue";
import Palette from "./Palette.vue";
import RecordTable from "./RecordTable.vue";
import Pager from "./Pager.vue";
import Dashboard from "./Dashboard.vue";
import { PanelLeft, Ellipsis, LogOut, Building2, Search } from "@lucide/vue";
import { icons, label, permitted } from "./navigation";
import SignIn from "./SignIn.vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import Members from "./Members.vue";
import Catalog from "./Catalog.vue";
import Orders from "./Orders.vue";
import Warehouse from "./Warehouse.vue";
import InterWarehouse from "./InterWarehouse.vue";
import Pos from "./Pos.vue";
import Finance from "./Finance.vue";
import Reports from "./Reports.vue";
import Repairs from "./Repairs.vue";
import Quotes from "./Quotes.vue";
import BlindCountWorkspace from "./BlindCountWorkspace.vue";
import { formatRoute, parseRoute, type Route, type View } from "./route";
import { applyTheme, theme, THEMES, type Theme } from "./theme";
import { clearPending, inspectPending, loadPendingSku, newOperationRef, pendingKey, releaseRecordedPending, savePending } from "./pending";
import { directReceiptQuantity } from "./unit-quantity";

const ctx = ref<Context | null>(null);
watch(() => ctx.value?.site_timezone, zone => { siteTimezone.value = zone || "UTC"; }, { flush: "sync" });
const companyId = ref("");
const logo = import.meta.env.BASE_URL + "logo.svg";
const view = ref<View>("home");
const inviteToken = ref(location.hash.match(/^#\/invite\/([\w-]{20,100})$/)?.[1] ?? "");
const joined = ref(false);
const expired = ref(false);
const booting = ref(true);
const authError = ref(false);
const loadingCompany = ref(false);
const reportPending = ref(false);
const reportFailed = ref(false);
let reportRequest = 0;
function resetStockReport() {
  reportRequest++;
  reportPending.value = false;
  reportFailed.value = false;
}
let companyEpoch = 0;
const companyReady = computed(() => !loadingCompany.value && !!companyId.value && ctx.value?.company_id === companyId.value);
const isCurrentCompany = (id: string, epoch: number) => companyId.value === id && companyEpoch === epoch;
const products = ref<Product[]>([]);
const locations = ref<Location[]>([]);
const balances = ref<Balance[]>([]);
const movements = ref<Movement[]>([]);
const movementPage = ref(1);
const movementTotal = ref(0);
const movementBusy = ref(false);
const movementFailed = ref(false);
const movementProduct = ref<Pick<Balance, "product_id" | "sku"> | null>(null);
const movementHeading = ref<HTMLHeadingElement>();
let movementRequest = 0;

function resetMovementHistory() {
  movementRequest++;
  movements.value = [];
  movementProduct.value = null;
  movementPage.value = 1;
  movementTotal.value = 0;
  movementBusy.value = movementFailed.value = false;
}

const receiptProduct = ref<SkuSelection | null>(null);
const receiptProductTouched = ref(false);
function chooseReceiptProduct(product: SkuSelection | null) {
  receiptProductTouched.value = true;
  receiptProduct.value = product;
}
const receiptBarcodePending = ref(false);
const productId = computed(() => receiptProduct.value?.product_id ?? "");
const locationId = ref("");
const shelfSearch = ref("");
const quantity = ref("");
const receiptCost = ref<ReceiptCost | null>({});
const reviewedUnits = computed(() => directReceiptQuantity(quantity.value));
const serialText = ref("");
const batchNumber = ref("");
const step = ref<"form" | "review" | "done">("form");
const busy = ref(false);
const error = ref<ApiError | null>(null);
const fieldErrors = ref<{ product?: boolean; shelf?: boolean; quantity?: boolean; serials?: boolean; batch?: boolean }>({});
const result = ref<ReceiptResult | null>(null);
const receiptResultSku = ref("");
const receiptPostingTime = computed(() => {
  const value = result.value?.posted_at;
  return typeof value === "string" && /Z$/.test(value) && Number.isFinite(Date.parse(value)) ? value : "";
});
const replayed = ref(false);
const receiptReadOnly = ref(false);
const pending = ref<ReceiptRequest | null>(null);
const receiptStorageError = ref(false);
const pendingSlotBlocked = ref(false);
function recoverLocalPending() {
  const receiptKey = key.value;
  if (!canReceive.value || !receiptKey) return;
  try {
    pending.value = inspectPending(localStorage, receiptKey, companyId.value);
    pendingSlotBlocked.value = false;
  } catch {
    pendingSlotBlocked.value = true;
  }
}

const receiptDiscardError = ref(false);
const pendingCheckNotice = ref<"newer" | "blocked">();
const receiptResultBusy = ref(false);
const pendingReferenceCopy = ref<"copied" | "manual">();
const pendingHandoffCopy = ref<"copied" | "manual">();
const receiptResultCheck = ref<{ status: "unconfirmed" | "error" } | { status: "recorded"; receipt: ReceiptResult }>();
let receiptResultTicket = 0;
let handoffCopyTicket = 0;

const caps = computed(() => ctx.value?.capabilities ?? []);
const views = computed(() => permitted(caps.value, ctx.value?.blind_count_workspace === true, ctx.value?.pos_enabled === true));
const current = computed(() => ctx.value?.companies.find(c => c.company_id === companyId.value));
provide(profitAccess, computed(() => canViewProfit(current.value?.role)));
const tablet = matchMedia("(min-width:761px) and (max-width:1100px)");
const compact = ref(tablet.matches);
tablet.addEventListener("change", event => { compact.value = event.matches; });
const collapsed = ref(false);
const moreButton = ref<HTMLButtonElement>();
function toggleMore() {
  more.value = !more.value;
  if (more.value) nextTick(() => document.querySelector<HTMLAnchorElement>(".rail .secondary")?.focus());
}
function dismissMore() {
  if (!more.value) return;
  more.value = false;
  moreButton.value?.focus();
}
const more = ref(false);
const switching = ref(false);
const dashboard = ref("overview");
const saving = ref(false);
const saveFailed = ref(false);
const stockFailed = ref(false);
const dashboardMovements = ref<Movement[]>([]);
const dashboardMovementBusy = ref(false);
const dashboardMovementFailed = ref(false);
let dashboardMovementRequest = 0;

function resetDashboardMovements() {
  dashboardMovementRequest++;
  dashboardMovements.value = [];
  dashboardMovementBusy.value = dashboardMovementFailed.value = false;
}
const balanceTotal = ref(0);
type InstallRequest=Event & {prompt:()=>Promise<void>};
const installer=ref<InstallRequest>();
window.addEventListener("beforeinstallprompt", event=>{
  event.preventDefault();
  installer.value=event as InstallRequest;
});
async function install(){
  const request=installer.value;
  installer.value=undefined;
  await request?.prompt();
}
const offline=ref(!navigator.onLine);
window.addEventListener("offline",()=>{offline.value=true;});
window.addEventListener("online",async()=>{
  await checkSession();
  offline.value=!navigator.onLine;
  if(!offline.value && ctx.value && !expired.value) await refresh();
});
const query = ref(new URLSearchParams(location.hash.split("?")[1]));
const filter = ref("");
const stockPage = ref(1);
const stockUpdating = ref(false);
const receivingBalanceUnavailable = ref(false);
function navigate(target: View, q = "", stage = "") {
  const params = new URLSearchParams();
  if (q) params.set("q",q);
  if (stage) params.set("stage", stage);
  location.hash = formatRoute({companyId:companyId.value,view:target}) + (params.size ? "?" + params : "");
}
function startReceipt(p: Product) {
  if (!canReceive.value) return;
  if (!pending.value && !quantity.value && step.value === "form") {
    if (!products.value.some(row => row.product_id === p.product_id)) products.value.push(p);
    receiptProduct.value = p;
  }
  navigate("receiving");
}
let stockTimer: ReturnType<typeof setTimeout> | undefined;
function cancelStockTimer() {
  clearTimeout(stockTimer);
  stockTimer = undefined;
}
function pageFromStockRoute() {
  const page = Number(query.value.get("page"));
  return Number.isSafeInteger(page) && page > 0 ? page : 1;
}
function setStockSearchPage(page: number) {
  stockPage.value = page;
  const params = new URLSearchParams();
  if (filter.value.trim()) params.set("q", filter.value.trim());
  if (page > 1) params.set("page", String(page));
  query.value = params;
  syncHash();
}
function searchStock(page = 1) {
  setStockSearchPage(page);
  cancelStockTimer();
  // An older page or search must not settle during this search's debounce.
  refreshId++;
  stockFailed.value = false;
  stockUpdating.value = true;
  stockTimer = setTimeout(submitStockSearch, 200);
}
function submitStockSearch() {
  if (stockTimer === undefined) return;
  cancelStockTimer();
  if (view.value === "stock") void refreshStockSearch();
}
let generation = 0;
let refreshId = 0;
let stockLookupsReady = false;
async function selectDashboard(next: string) {
  const token = generation;
  dashboard.value = next;
  saving.value = true;
  saveFailed.value = false;
  try {
    await api.saveDashboard(companyId.value, next);
  } catch (e) {
    if (generation === token) { saveFailed.value = true; noteSession(e); }
  } finally {
    if (generation === token) saving.value = false;
  }
}
const canManageOrders = computed(() => caps.value.includes("manage_orders"));
const canBlindCount = computed(() => ctx.value?.blind_count_workspace === true);
const canReceive = computed(() => caps.value.includes("receive_stock"));
const product = computed(() => products.value.find((p) => p.product_id === productId.value) ?? receiptProduct.value);
const needsSerial = computed(() => ["serial", "serial_batch"].includes(product.value?.tracking ?? "none"));
const needsBatch = computed(() => ["batch", "serial_batch"].includes(product.value?.tracking ?? "none"));
const serialNumbers = computed(() => serialText.value.split(/[\r\n,]+/).map((value) => value.trim()).filter(Boolean));
const stockIdentifier = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$/;
const selectedShelf = computed(() => locations.value.find((l) => l.location_id === locationId.value));
const shelves = computed(() => {
  const needle = shelfSearch.value.trim().toLowerCase();
  return locations.value.filter(
    (l) => l.active && (!needle || l.location_code.toLowerCase().includes(needle) || l.warehouse_name.toLowerCase().includes(needle)),
  );
});
const key = computed(() =>
  ctx.value ? pendingKey(location.origin, companyId.value, ctx.value.user.login) : "",
);
function reviewedReceiptSku(request: ReceiptRequest | null) {
  if (!request || !key.value || request.company_id !== companyId.value) return "";
  const listed = products.value.find(row => row.product_id === request.product_id)?.sku || "";
  try { return loadPendingSku(localStorage, key.value, request) || listed; }
  catch { return listed; }
}
const pendingSku = computed(() => reviewedReceiptSku(pending.value));
const totalFor = (b: Balance) => numberFormat.value.format(Number(b.total_quantity));
const fmt = (q: string) => numberFormat.value.format(Number(q));
const when = (iso: string) => dateFormat.value.format(new Date(iso));
const shelfName = (id: string) => {
  const l = locations.value.find((x) => x.location_id === id);
  return l ? { code: l.location_code, warehouse: l.warehouse_name } : { code: id, warehouse: "" };
};

const linkedOrder = ref<Pick<Route, "companyId" | "orderReference">>();
const linkedOrderReference = computed(() => view.value === "orders" && linkedOrder.value?.companyId === companyId.value
  ? linkedOrder.value.orderReference : undefined);

async function boot() {
  try {
    booting.value = true;
    ctx.value = await api.context();
    query.value = new URLSearchParams(location.hash.split("?")[1]);
    const route = parseRoute(location.hash);
    linkedOrder.value = route.orderReference ? route : undefined;
    const hints = [route.companyId, new URLSearchParams(location.search).get("company"), localStorage.getItem("smartstock:company")];
    const available = ctx.value.companies;
    companyId.value = hints.find((id) => id && available.some((company) => company.company_id === id))
      ?? available[0]?.company_id ?? "";
    view.value = route.view;
    if (companyId.value) await loadCompany();
  } catch (e) {
    if (e instanceof ApiError && e.code === "authentication_required") authError.value = true;
    else error.value = e as ApiError;
  } finally {
    booting.value = false;
  }
}

async function loadCompany() {
  const id = companyId.value;
  const epoch = ++companyEpoch;
  generation++;
  stockLookupsReady = false;
  cancelStockTimer();
  stockUpdating.value = false;
  loadingCompany.value = true;
  resetStockReport();
  receiptProduct.value = null;
  receiptProductTouched.value = false;
  receiptBarcodePending.value = false;
  locationId.value = quantity.value = shelfSearch.value = serialText.value = batchNumber.value = "";
  switching.value = true;
  more.value = saving.value = saveFailed.value = stockFailed.value = false;
  returnPositions.clear();
  products.value = [];
  locations.value = [];
  balances.value = [];
  resetMovementHistory();
  resetDashboardMovements();
  pending.value = null;
  pendingSlotBlocked.value = false;
  filter.value = view.value === "stock" ? query.value.get("q") ?? "" : "";
  stockPage.value = pageFromStockRoute();
  step.value = "form";
  result.value = null;
  receiptResultSku.value = "";
  error.value = null;
  fieldErrors.value = {};
  receiptStorageError.value = receiptDiscardError.value = false;
  try {
    const selected = await api.context(id);
    if (!isCurrentCompany(id, epoch)) return;
    if (selected.company_id !== id) throw new ApiError("permission_denied", 403, "Company context did not match");
    ctx.value = selected;
    dashboard.value = selected.dashboard_view ?? "overview";
    if (!views.value.includes(view.value) && view.value !== "blindCount") view.value = "home";
    localStorage.setItem("smartstock:company", id);
    syncHash();
    if (canReceive.value) recoverLocalPending();
    if (view.value !== "blindCount") await refresh();
  } catch (e) {
    if (!isCurrentCompany(id, epoch)) return;
    noteSession(e);
    error.value = e as ApiError;
    if (ctx.value) ctx.value = { ...ctx.value, company_id: undefined, capabilities: [] };
  } finally {
    if (isCurrentCompany(id, epoch)) switching.value = loadingCompany.value = false;
  }
}

async function refreshCapabilities(ownershipChanged = false) {
  const token = generation;
  if (switching.value || !companyId.value) return;
  try {
    const selected = await api.context(companyId.value);
    if (token !== generation) return;
    if (selected.user.login !== ctx.value?.user.login) { location.reload(); return; }
    if (selected.capabilities?.join() !== caps.value.join() ||
        (selected.blind_count_workspace === true) !== (ctx.value?.blind_count_workspace === true) ||
        (selected.pos_enabled === true) !== (ctx.value?.pos_enabled === true) ||
        (selected.stock_document_export === true) !== (ctx.value?.stock_document_export === true) ||
        (selected.interwarehouse_transfers === true) !== (ctx.value?.interwarehouse_transfers === true) ||
        selected.putaway_warehouses?.join() !== ctx.value?.putaway_warehouses?.join() ||
        (selected.blind_count_review === true) !== (ctx.value?.blind_count_review === true) ||
        (selected.supplier_price_review === true) !== (ctx.value?.supplier_price_review === true) ||
        selected.companies.find(c => c.company_id === companyId.value)?.role !== current.value?.role) {
      if (ownershipChanged && permitted(selected.capabilities ?? []).includes("members")) {
        ctx.value = selected;
        dashboard.value = selected.dashboard_view ?? "overview";
        await refresh();
      } else await loadCompany();
    }
  } catch (e) {
    if (token !== generation) return;
    noteSession(e);
    if (e instanceof ApiError && ["permission_denied", "company_inactive"].includes(e.code)) await loadCompany();
  }
}

async function acceptInvite() {
  busy.value = true;
  error.value = null;
  try {
    const result = await api.acceptInvitation(inviteToken.value);
    history.replaceState(null, "", `#/${result.company_id}/home`);
    inviteToken.value = "";
    joined.value = true;
    await boot();
  } catch (e) {
    noteSession(e);
    error.value = e as ApiError;
  } finally {
    busy.value = false;
  }
}

function focusMain() {
  document.getElementById("main")?.focus();
}

function syncHash() {
  if (inviteToken.value) return;
  const next = formatRoute({ companyId: companyId.value, view: view.value, orderReference: linkedOrderReference.value }) + (query.value.size ? "?" + query.value : "");
  if (next && location.hash !== next) history.replaceState(null, "", next);
}

function noteSession(e: unknown) {
  if (e instanceof ApiError && e.code === "authentication_required") expired.value = true;
}

const returnPositions=new Map<string,{top:number;focus:string}>();
function stockShelfLink(warehouse: string, shelf: string) {
  return formatRoute({ companyId: companyId.value, view: "warehouse" }) +
    "?" + new URLSearchParams({ warehouse, shelf });
}
function rememberPosition(){
  if(view.value!=="stock") return;
  const active=document.activeElement as HTMLElement|null;
  returnPositions.set(location.hash,{top:window.scrollY,focus:active?.dataset.shelf??""});
}
function onHashChange() {
  const invite = location.hash.match(/^#\/invite\/([\w-]{20,100})$/)?.[1];
  if (invite) { inviteToken.value = invite; return; }
  const route = parseRoute(location.hash);
  linkedOrder.value = route.orderReference ? route : undefined;
  if (location.hash === "#main") return;
  inviteToken.value = "";
  more.value = false;
  query.value = new URLSearchParams(location.hash.split("?")[1]);
  if (route.view === "stock") {
    filter.value = query.value.get("q") ?? "";
    stockPage.value = pageFromStockRoute();
    if (view.value === "stock") {
      cancelStockTimer();
      void refresh();
    }
    const position=returnPositions.get(location.hash);
    if(position) nextTick(()=>requestAnimationFrame(()=>{
      const target=Array.from(document.querySelectorAll<HTMLElement>("[data-shelf]")).find(el=>el.dataset.shelf===position.focus);
      (target??document.querySelector<HTMLElement>("[data-test=stock-filter]"))?.focus({preventScroll:true});
      window.scrollTo(0,position.top);
    }));
  }
  view.value = route.view;
  if (route.companyId && route.companyId !== companyId.value && ctx.value?.companies.some((c) => c.company_id === route.companyId)) {
    companyId.value = route.companyId;
  } else if (!views.value.includes(view.value) && view.value !== "blindCount") {
    view.value = "home";
    syncHash();
  }
}

async function signOut() {
  try {
    await api.logout();
    if (localStorage.getItem("smartstock:shared")) {
      localStorage.removeItem("smartstock:company");
      sessionStorage.removeItem("smartstock:active");
      localStorage.removeItem("smartstock:shared");
    }
    location.href="/smartstock";
  } catch { window.alert(t("syncFailed")); }
}

async function locationsForCompany(id:string,token:number) {
  const result=await api.locations(id);
  for(let page=2;(page-1)*100<result.total && token===generation;page++){
    const next=await api.locations(id,undefined,page);
    result.locations.push(...next.locations);
  }
  return result;
}
async function readStockBalances(id: string, search: string, requestedPage: number, current: () => boolean) {
  const read = async (page: number) => {
    const result = await api.balances(id, search, page);
    if (result?.page !== page || !Number.isSafeInteger(result.page_size) || result.page_size < 1 ||
      !Number.isSafeInteger(result.total) || result.total < 0 || !Array.isArray(result.balances)) {
      throw new ApiError("server", 502, "Stock balances did not match the requested page.");
    }
    return result;
  };
  const result = await read(requestedPage);
  const last = Math.max(1, Math.ceil(result.total / result.page_size));
  if (!current() || result.balances.length || last >= requestedPage) return result;
  // The original page is already known to be gone. If the fallback read
  // fails, Retry should fetch this corrected page, not the missing one.
  setStockSearchPage(last);
  return read(last);
}

function isTemporaryBalanceFailure(error: unknown): boolean {
  return error instanceof ApiError && (error.code === "network" || error.status === 429 || error.status >= 500);
}

function retryStockRead() {
  if (view.value === "stock") refreshVisibleStock();
  else if (view.value === "receiving" && !stockUpdating.value && !expired.value && !offline.value) {
    if (receivingBalanceUnavailable.value) void retryReceivingBalances();
    else void refresh();
  }
}

async function retryReceivingBalances() {
  const id = companyId.value;
  const token = generation;
  const request = ++refreshId;
  const current = () => token === generation && id === companyId.value && request === refreshId && view.value === "receiving";
  stockFailed.value = false;
  receivingBalanceUnavailable.value = false;
  stockUpdating.value = true;
  try {
    const result = await api.balances(id);
    if (!current()) return;
    balanceTotal.value = result.total;
    balances.value = result.balances;
  } catch (error) {
    if (!current()) return;
    noteSession(error);
    receivingBalanceUnavailable.value = isTemporaryBalanceFailure(error);
    stockFailed.value = true;
  } finally {
    if (current()) stockUpdating.value = false;
  }
}

function refreshVisibleStock() {
  if (view.value !== "stock" || stockUpdating.value || expired.value || offline.value) return;
  void refreshStockSearch();
}

async function refreshStockSearch() {
  // Shell/navigation loads still fetch shelf labels and recent movements. A
  // search or page change only needs a fresh set of balances once those exist.
  if (!stockLookupsReady) return refresh();
  const id = companyId.value;
  const token = generation;
  const request = ++refreshId;
  const current = () => token === generation && id === companyId.value && request === refreshId && view.value === "stock";
  stockFailed.value = false;
  stockUpdating.value = true;
  try {
    const result = await readStockBalances(id, filter.value.trim(), stockPage.value, current);
    if (!current()) return;
    if (stockPage.value !== result.page) setStockSearchPage(result.page);
    balances.value = result.balances;
    balanceTotal.value = result.total;
  } catch (e) {
    if (current()) {
      noteSession(e);
      stockFailed.value = true;
    }
  } finally {
    if (current()) stockUpdating.value = false;
  }
}

function filterStockMovements(product: Pick<Balance, "product_id" | "sku"> | null) {
  if (view.value !== "stock" || expired.value || offline.value ||
      product?.product_id === movementProduct.value?.product_id) return;
  movementProduct.value = product;
  movementBusy.value = false;
  void refreshStockMovements(1);
  void nextTick(() => movementHeading.value?.focus());
}

async function refreshStockMovements(page = movementPage.value) {
  if (view.value !== "stock" || expired.value || offline.value || movementBusy.value) return;
  const id = companyId.value;
  const epoch = companyEpoch;
  const request = ++movementRequest;
  const product = movementProduct.value?.product_id;
  const current = () => request === movementRequest && isCurrentCompany(id, epoch) && view.value === "stock";
  const read = async (number: number) => {
    const result = await api.movements(id, number, product);
    if (result?.page !== number || result.page_size !== 10 || !Number.isSafeInteger(result.total) ||
      result.total < 0 || !Array.isArray(result.movements) ||
      (product && result.movements.some(row => row?.product_id !== product))) {
      throw new ApiError("server", 502, "Movement history did not match the requested page.");
    }
    return result;
  };
  movementPage.value = page;
  movementBusy.value = true;
  movementFailed.value = false;
  try {
    let result = await read(page);
    if (!current()) return;
    const last = Math.max(1, Math.ceil(result.total / 10));
    if (!result.movements.length && last < page) {
      movementPage.value = last;
      result = await read(last);
    }
    if (!current()) return;
    movements.value = result.movements;
    movementTotal.value = result.total;
  } catch (error) {
    if (current()) {
      noteSession(error);
      movementFailed.value = true;
    }
  } finally {
    if (current()) movementBusy.value = false;
  }
}

async function refreshDashboardMovements() {
  if (view.value !== "home" || expired.value || offline.value) return;
  const id = companyId.value;
  const epoch = companyEpoch;
  const token = ++dashboardMovementRequest;
  const current = () => token === dashboardMovementRequest && isCurrentCompany(id, epoch) && view.value === "home";
  dashboardMovementBusy.value = true;
  dashboardMovementFailed.value = false;
  dashboardMovements.value = [];
  try {
    const response = await api.movements(id);
    if (!current()) return;
    if (response?.page !== 1 || response.page_size !== 10 || !Array.isArray(response.movements)) {
      throw new ApiError("server", 502, "Dashboard movements did not match the requested page.");
    }
    dashboardMovements.value = response.movements;
  } catch (error) {
    if (current()) {
      noteSession(error);
      dashboardMovementFailed.value = true;
    }
  } finally {
    if (current()) dashboardMovementBusy.value = false;
  }
}

async function refresh() {
  const id = companyId.value;
  const request = ++refreshId;
  const token = generation;
  const readView = view.value;
  const stockView = readView === "stock";
  const balanceView = stockView || readView === "receiving";
  const dashboardRead = readView === "home";
  const current = () => token === generation && id === companyId.value && request === refreshId &&
    (!balanceView || view.value === readView);
  stockFailed.value = false;
  receivingBalanceUnavailable.value = false;
  if (balanceView) stockUpdating.value = true;
  if (dashboardRead) void refreshDashboardMovements();
  const requestedPage = stockView ? stockPage.value : 1;
  const stockBalances = (stockView
    ? readStockBalances(id, filter.value.trim(), requestedPage, current)
    : api.balances(id)
  ).catch(error => {
    // An unavailable balance display must not discard an independently
    // verified catalog or shelf list. Authentication and permission failures
    // still take the original fail-closed path.
    if (!isTemporaryBalanceFailure(error)) throw error;
    if (current()) {
      noteSession(error);
      stockFailed.value = true;
    }
    return null;
  });
  if (stockView) void refreshStockMovements();
  const [p, l, b, m] = await Promise.all([
    canReceive.value ? api.products(id) : Promise.resolve({ products: [] as Product[] }),
    locationsForCompany(id,token),
    stockBalances,
    stockView || dashboardRead ? Promise.resolve(null) : api.movements(id),
  ]).catch((e) => {
    if (current()) { noteSession(e); stockFailed.value = true; }
    return [{ products: products.value }, { locations: locations.value }, { balances: balances.value, total: balanceTotal.value, page: requestedPage }, null] as const;
  });
  if (!current()) return;
  stockLookupsReady = !stockFailed.value || b === null;
  receivingBalanceUnavailable.value = readView === "receiving" && b === null;
  products.value = p.products;
  locations.value = l.locations;
  if (b) {
    if (stockView && !stockFailed.value && stockPage.value !== b.page) setStockSearchPage(b.page);
    balanceTotal.value = b.total;
    balances.value = b.balances;
  }
  if (balanceView) stockUpdating.value = false;
  if(view.value==="stock"){
    const position=returnPositions.get(location.hash);
    if(position?.focus) nextTick(()=>{
      const target=Array.from(document.querySelectorAll<HTMLElement>("[data-shelf]")).find(el=>el.dataset.shelf===position.focus);
      if(target){ target.focus({preventScroll:true}); window.scrollTo(0,position.top); }
      returnPositions.delete(location.hash);
    });
  }
  if (m && view.value !== "stock") movements.value = m.movements;
  // A late catalog refresh must not override a cleared selection or attach
  // an already-entered quantity to a product the operator did not choose.
  if (products.value.length === 1 && !receiptProduct.value && !receiptProductTouched.value && !quantity.value && step.value === "form") {
    receiptProduct.value = products.value[0];
  }
}

async function downloadReport() {
  if (view.value !== "stock" || !companyReady.value || expired.value || reportPending.value) return;
  const id = companyId.value;
  const epoch = companyEpoch;
  const request = ++reportRequest;
  const current = () => request === reportRequest && isCurrentCompany(id, epoch) && view.value === "stock";
  reportPending.value = true;
  reportFailed.value = false;
  try {
    const r = await api.stockReport(id);
    if (!current() || expired.value) return;
    if (r?.company_id !== id || r.filename !== "stock-report.csv" || typeof r.csv !== "string" || !r.csv.trim()) {
      throw new ApiError("server", 502, "Stock report did not match the requested company and format.");
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob(["\ufeff" + r.csv], { type: "text/csv" }));
    link.download = r.filename;
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) {
    if (current()) {
      noteSession(e);
      reportFailed.value = true;
    }
  } finally {
    if (current()) reportPending.value = false;
  }
}

function validate(): boolean {
  fieldErrors.value = {
    product: !product.value?.unit_code,
    shelf: !selectedShelf.value?.active,
    quantity: reviewedUnits.value === null,
    serials: needsSerial.value && (serialNumbers.value.length !== Number(reviewedUnits.value) || serialNumbers.value.length > 1000
      || serialNumbers.value.some((value) => !stockIdentifier.test(value))
      || new Set(serialNumbers.value.map((value) => value.toLowerCase())).size !== serialNumbers.value.length),
    batch: needsBatch.value && !stockIdentifier.test(batchNumber.value.trim()),
  };
  return !Object.values(fieldErrors.value).some(Boolean);
}

function toReview() {
  if (expired.value || busy.value || pending.value || pendingSlotBlocked.value ||
      receiptBarcodePending.value || !companyReady.value) return;
  error.value = null;
  receiptStorageError.value = false;
  if (validate() && receiptCost.value) step.value = "review";
}

function clearSettledReceipt(receiptKey: string, operationRef: string) {
  try {
    clearPending(localStorage, receiptKey, operationRef);
  } catch {
    // Browser cleanup cannot change the server's answer. A retained reference can be replayed.
  }
}

async function send(request: ReceiptRequest) {
  if (expired.value || offline.value || busy.value || !companyReady.value || request.company_id !== companyId.value) return;
  const receiptKey = key.value;
  const reviewedSku = reviewedReceiptSku(request);
  const receiptEpoch = companyEpoch;
  const isCurrentReceipt = () => companyReady.value && key.value === receiptKey && pending.value?.operation_ref === request.operation_ref;
  busy.value = true;
  error.value = null;
  try {
    const { status, data } = await api.postReceipt(request);
    if (!matchesPendingReceipt(data, request) || !matchesReceiptTracking(data, request)) {
      throw new ApiError("server", 502, "Stock receipt did not match the reviewed movement.");
    }
    clearSettledReceipt(receiptKey, request.operation_ref);
    if (!isCurrentReceipt()) return;
    pending.value = null;
    result.value = data;
    receiptResultSku.value = data.product_id === request.product_id && data.operation_ref === request.operation_ref ? reviewedSku : "";
    replayed.value = status === 200;
    receiptReadOnly.value = false;
    step.value = "done";
    await refresh();
  } catch (e) {
    if (request.company_id !== companyId.value) return;
    const failure = e as ApiError;
    // A structured gateway error can arrive after the stock movement committed.
    const unverified = failure.uncertain || failure.status >= 500;
    if (!unverified && failure.code !== "authentication_required") clearSettledReceipt(receiptKey, request.operation_ref);
    if (!isCurrentReceipt()) return;
    error.value = failure;
    noteSession(failure);
    if (failure.code === "authentication_required") {
      // Keep the review and the saved reference. Sending stays blocked until sign-in.
      step.value = "review";
    } else if (unverified) {
      step.value = "form";
    } else {
      pending.value = null;
      const shelfUnavailable = failure.code === "location_not_found";
      step.value = failure.code === "unit_mismatch" || shelfUnavailable ? "form" : "review";
      if (shelfUnavailable) {
        locationId.value = "";
        fieldErrors.value = { ...fieldErrors.value, shelf: true };
        await refresh();
      } else if (failure.code === "unit_mismatch") {
        quantity.value = serialText.value = batchNumber.value = "";
        const selected = receiptProduct.value;
        // The rejected write no longer has a pending reference. Fence follow-up reads separately.
        const stillEditingRejectedProduct = () =>
          isCurrentCompany(request.company_id, receiptEpoch) && companyReady.value && key.value === receiptKey &&
          view.value === "receiving" && step.value === "form" && !pending.value && productId.value === request.product_id;
        await refresh();
        if (selected?.product_id === request.product_id && stillEditingRejectedProduct() &&
            !products.value.some(row => row.product_id === request.product_id)) {
          const catalog = await api.products(request.company_id, selected.sku, true).catch(() => undefined);
          if (catalog && stillEditingRejectedProduct()) {
            receiptProduct.value = catalog.products.find(row => row.product_id === request.product_id && row.active) ?? null;
          }
        }
      }
    }
  } finally {
    busy.value = false;
  }
}

function confirm() {
  if (expired.value || busy.value || pending.value || pendingSlotBlocked.value || !companyReady.value || offline.value) return;
  if (!validate()) {
    step.value = "form";
    return;
  }
  const unit = product.value?.unit_code;
  const units = reviewedUnits.value;
  if (expired.value || busy.value || pending.value || !companyReady.value || !unit || !selectedShelf.value || !units) return;
  if (offline.value || !receiptCost.value) return;
  const receiptKey = key.value;
  if (!receiptKey) return;
  // A different tab may have saved a pending request while this form was in review.
  try {
    const existing = inspectPending(localStorage, receiptKey, companyId.value);
    if (existing) {
      pending.value = existing;
      pendingCheckNotice.value = "newer";
      step.value = "form";
      return;
    }
  } catch {
    pendingSlotBlocked.value = true;
    step.value = "form";
    return;
  }
  const request: ReceiptRequest = {
    ...receiptCost.value,
    company_id: companyId.value,
    product_id: productId.value,
    warehouse_id: selectedShelf.value.warehouse_id,
    location_id: locationId.value,
    operation_ref: newOperationRef(),
    quantity: units,
    expected_unit_code: unit,
    ...(needsSerial.value ? { serial_numbers: serialNumbers.value } : {}),
    ...(needsBatch.value ? { batch_number: batchNumber.value.trim() } : {}),
  };
  // Keep the reference before sending so a reload can check the same operation.
  receiptStorageError.value = false;
  try {
    savePending(localStorage, receiptKey, request, product.value?.sku);
  } catch {
    receiptStorageError.value = true;
    return;
  }
  pending.value = request;
  return send(request);
}

async function copyPendingReceiptReference() {
  const reference = pending.value?.operation_ref;
  const scope = key.value;
  if (!reference || !scope || view.value !== "receiving") return;
  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(reference);
      copied = true;
    }
  } catch { /* The exact reference stays visible for copying manually. */ }
  if (key.value === scope && pending.value?.operation_ref === reference && view.value === "receiving") {
    pendingReferenceCopy.value = copied ? "copied" : "manual";
  }
}

const showPendingHandoff = computed(() => receiptResultCheck.value?.status === "unconfirmed" ||
  receiptResultCheck.value?.status === "error" || pendingCheckNotice.value === "blocked");
const pendingHandoffText = computed(() => {
  const request = pending.value;
  if (!request || !showPendingHandoff.value) return "";
  const shelf = locations.value.find(row => row.location_id === request.location_id &&
    row.warehouse_id === request.warehouse_id);
  const destination = shelf?.warehouse_name && shelf.location_code
    ? [t("colShelf") + ": " + shelf.warehouse_name + " / " + shelf.location_code]
    : [t("pendingHandoffWarehouseId") + ": " + request.warehouse_id,
       t("pendingHandoffShelfId") + ": " + request.location_id];
  return [
    t("pendingHandoffStatus"),
    t("pendingOperationReference") + " " + request.operation_ref,
    (pendingSku.value ? t("colSku") + ": " + pendingSku.value : t("product") + ": " + request.product_id),
    t("colQty") + ": " + fmt(request.quantity) + " " + request.expected_unit_code,
    ...destination,
  ].join("\n");
});
async function copyPendingHandoff() {
  const message = pendingHandoffText.value;
  const savedKey = key.value;
  const ref = pending.value?.operation_ref;
  if (!message || !savedKey || !ref || !companyReady.value || expired.value || view.value !== "receiving") return;
  const attempt = ++handoffCopyTicket;
  const checked = receiptResultTicket;
  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(message);
      copied = true;
    }
  } catch { /* An exact, selectable copy remains visible if the browser declines. */ }
  if (attempt === handoffCopyTicket && checked === receiptResultTicket && companyReady.value &&
      key.value === savedKey && pending.value?.operation_ref === ref && view.value === "receiving" &&
      pendingHandoffText.value === message && !expired.value) pendingHandoffCopy.value = copied ? "copied" : "manual";
}

function matchesPendingReceipt(record: ReceiptResult | undefined, request: ReceiptRequest): record is ReceiptResult {
  return typeof record?.movement_id === "string" && !!record.movement_id &&
    record.operation_ref === request.operation_ref && record.warehouse_id === request.warehouse_id &&
    record.location_id === request.location_id && record.product_id === request.product_id &&
    record.quantity === request.quantity && record.unit === request.expected_unit_code;
}

// Direct POST returns reviewed tracking identities; the read-only status endpoint intentionally redacts them.
function matchesReceiptTracking(record: ReceiptResult, request: ReceiptRequest): boolean {
  if (record.batch_number !== request.batch_number) return false;
  if (!request.serial_numbers) return record.serial_numbers === undefined;
  const actual = record.serial_numbers;
  if (!Array.isArray(actual) || actual.some(serial => typeof serial !== "string") ||
      actual.length !== request.serial_numbers.length) return false;
  const expected = [...request.serial_numbers].sort();
  return [...actual].sort().every((serial, index) => serial === expected[index]);
}

async function checkPendingReceipt() {
  const request = pending.value;
  if (!request || receiptResultCheck.value?.status === "recorded" || receiptResultBusy.value ||
      busy.value || expired.value || offline.value || !companyReady.value) return;
  const initialKey = key.value;
  if (!initialKey || request.company_id !== companyId.value || view.value !== "receiving") return;
  pendingCheckNotice.value = undefined;
  pendingHandoffCopy.value = undefined;
  handoffCopyTicket++;
  try {
    const saved = inspectPending(localStorage, initialKey, request.company_id);
    if (saved && saved.operation_ref !== request.operation_ref) {
      pending.value = saved;
      pendingCheckNotice.value = "newer";
      return;
    }
  } catch {
    pendingCheckNotice.value = "blocked";
    return;
  }
  const ticket = ++receiptResultTicket;
  const current = () => ticket === receiptResultTicket && key.value === initialKey && companyReady.value &&
    view.value === "receiving" && pending.value?.operation_ref === request.operation_ref;
  receiptResultBusy.value = true;
  receiptResultCheck.value = undefined;
  try {
    const reply = await api.receiptResult(request.company_id, request.warehouse_id, request.operation_ref);
    if (!current()) return;
    if (reply?.status === "unconfirmed") {
      receiptResultCheck.value = { status: "unconfirmed" };
    } else if (reply?.status === "recorded" && matchesPendingReceipt(reply.receipt, request)) {
      receiptResultCheck.value = { status: "recorded", receipt: reply.receipt };
    } else {
      receiptResultCheck.value = { status: "error" };
    }
  } catch (e) {
    if (current()) {
      noteSession(e);
      receiptResultCheck.value = { status: "error" };
    }
  } finally {
    if (current()) receiptResultBusy.value = false;
  }
}

function viewRecordedReceipt() {
  const request = pending.value;
  const checked = receiptResultCheck.value;
  const savedKey = key.value;
  if (!request || checked?.status !== "recorded" || !savedKey || !companyReady.value || expired.value ||
      busy.value || receiptResultBusy.value || view.value !== "receiving" ||
      !matchesPendingReceipt(checked.receipt, request)) return;
  receiptDiscardError.value = false;
  const reviewedSku = reviewedReceiptSku(request);
  let current: ReceiptRequest | null;
  try {
    current = releaseRecordedPending(localStorage, savedKey, request);
  } catch {
    receiptDiscardError.value = true;
    return;
  }
  if (current) {
    pending.value = current;
    return;
  }
  pending.value = null;
  result.value = checked.receipt;
  receiptResultSku.value = reviewedSku;
  replayed.value = false;
  receiptReadOnly.value = true;
  error.value = null;
  step.value = "done";
  if (!offline.value) void refresh();
}

function again() {
  step.value = "form";
  result.value = null;
  receiptResultSku.value = "";
  quantity.value = "";
  serialText.value = batchNumber.value = "";
  locationId.value = "";
  error.value = null;
}

watch(companyId, (next, previous) => {
  if (linkedOrder.value && linkedOrder.value.companyId !== next) linkedOrder.value = undefined;
  if (previous && next && ctx.value && !booting.value) {
    if (parseRoute(location.hash).companyId !== next) { query.value = new URLSearchParams(); view.value = "home"; }
    loadCompany();
  }
}, { flush: "sync" });
watch([key, () => pending.value?.operation_ref, view], () => {
  receiptResultTicket++;
  receiptResultBusy.value = false;
  receiptResultCheck.value = undefined;
  pendingReferenceCopy.value = undefined;
  pendingHandoffCopy.value = undefined;
  pendingCheckNotice.value = undefined;
}, { flush: "sync" });
watch([productId, () => product.value?.tracking, () => product.value?.unit_code, locationId], () => {
  serialText.value = batchNumber.value = "";
}, { flush: "sync" });
watch(view, (next, previous) => {
  if (next !== "home") resetDashboardMovements();
  if (previous === "stock" && next !== "stock") {
    resetStockReport();
    resetMovementHistory();
  }
  cancelStockTimer();
  stockUpdating.value = false;
  if (!switching.value) {
    syncHash();
    if (!booting.value && ["home", "stock", "receiving"].includes(view.value)) refresh();
  }
  more.value = false;
  window.scrollTo(0, 0);
});
onMounted(() => {
  window.addEventListener("hashchange", onHashChange);
  window.addEventListener("focus", checkSession);
  return boot();
});
onBeforeUnmount(() => {
  resetStockReport();
  movementRequest++;
  cancelStockTimer();
  refreshId++;
  window.removeEventListener("hashchange", onHashChange);
  window.removeEventListener("focus", checkSession);
});
async function checkSession() {
  if (!ctx.value || expired.value || view.value === "blindCount") return;
  await refreshCapabilities();
}
async function reloadBlindCountSession() {
  if (view.value !== "blindCount") return;
  ctx.value = null;
  booting.value = true;
  await boot();
}
const setTheme = (e: Event) =>
  applyTheme((e.target as HTMLSelectElement).value as Theme, document, localStorage, matchMedia("(prefers-color-scheme: dark)").matches);
const setLocale = (e: Event) => applyLocale((e.target as HTMLSelectElement).value as Locale, document, localStorage);
const input = "field";
const button = "action";
const movementColumns=computed(()=>[
  {id:"sku",title:t("colSku"),value:(m:Movement)=>m.sku || "–"},
  {id:"time",title:t("colWhen"),value:(m:Movement)=>m.posted_at,display:(m:Movement)=>movementTimeLabel(m.posted_at,m.posted_at_site)},
  {id:"shelf",title:t("colShelf"),value:(m:Movement)=>{
    const location = shelfName(m.location_id);
    return [m.warehouse_name || location.warehouse, m.location_code || location.code].filter(Boolean).join(" · ");
  }},
  {id:"quantity",title:t("colQty"),value:(m:Movement)=>Number(m.quantity),display:(m:Movement)=>movementQuantityFormat.value.format(Number(m.quantity))},
  {id:"actor",title:t("colActor"),value:(m:Movement)=>m.actor??"–"},
]);
</script>

<template>
  <a href="#main" @click.prevent="focusMain" class="sr-only focus:not-sr-only focus:absolute focus:start-0 focus:top-0 focus:z-10 focus:bg-white focus:p-3" data-test="skip">{{ t("skipToContent") }}</a>
  <div class="shell" :class="{ staffed: companyId && !inviteToken && !authError, collapsed }" @keydown.esc="dismissMore">
    <header class="topbar">
      <h1><img :src="logo" alt="" width="32" height="32" />{{ t("appName") }}</h1>
      <button v-if="companyId && !inviteToken" class="rail-toggle" :aria-label="t('navToggle')" :aria-expanded="collapsed === compact" @click="collapsed = !collapsed"><PanelLeft :size="20"/></button>
      <label v-if="ctx && ctx.companies.length" class="company-picker">
        <Building2 :size="18"/><span class="sr-only">{{ t("company") }}</span>
        <select v-model="companyId" :disabled="busy || booting" data-test="company">
          <option v-for="c in ctx.companies" :key="c.company_id" :value="c.company_id">{{ c.name }}</option>
        </select>
      </label>
      <nav v-if="ctx && companyId && !inviteToken && !switching" :aria-label="t('navLabel')" class="rail" :class="{expanded:more}">
        <a v-for="(v, i) in views" :key="v" :href="formatRoute({ companyId, view: v })" :aria-current="view === v ? 'page' : undefined"
           :class="{secondary:i >= 3}" :title="label(v)" :aria-label="label(v)" :data-test="'nav-' + v" @click="more = false">
          <component :is="icons[v]" :size="20"/><span>{{ label(v) }}</span>
        </a>
        <button v-if="views.length > 3" ref="moreButton" class="more" data-test="nav-more" :aria-expanded="more" @click="toggleMore"><Ellipsis :size="20"/>{{ views.indexOf(view) >= 3 ? label(view) : t("navMore") }}</button>
      </nav>
      <Palette v-if="ctx && ctx.company_id && !switching && !expired && !inviteToken" :key="companyId" :company="companyId" :login="ctx.user.login" :views="views" @navigate="navigate" @receive="startReceipt"/>
      <Inbox v-if="ctx?.company_id && !switching && !expired && !inviteToken && (canReceive || canManageOrders || views.includes('finance') || views.includes('catalog'))" :company="companyId" :key="companyId" :views="views"/>
      <button v-if="installer" type="button" class="action" @click="install">{{ t("installApp") }}</button>
      <div class="preferences">
        <label class="flex items-center gap-2">
          <span class="sr-only">{{ t("theme") }}</span>
          <select :value="theme" class="min-h-11 rounded border border-slate-400 bg-white px-2 dark:bg-slate-800" data-test="theme" @change="setTheme">
            <option v-for="th in THEMES" :key="th" :value="th">{{ t("theme" + th[0].toUpperCase() + th.slice(1)) }}</option>
          </select>
        </label>
        <label class="flex items-center gap-2">
          <span class="sr-only">{{ t("language") }}</span>
          <select :value="locale" class="min-h-11 rounded border border-slate-400 bg-white px-2 dark:bg-slate-800" data-test="locale" @change="setLocale">
            <option v-for="l in LOCALES" :key="l.code" :value="l.code">{{ l.label }}</option>
          </select>
        </label>
        <template v-if="ctx">
          <span class="text-slate-600 dark:text-slate-300" data-test="user">{{ ctx.user.name }}</span>
          <button type="button" class="min-h-11 rounded border border-slate-500 px-3 focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="sign-out" :title="t('signOut')" :aria-label="t('signOut')" @click="signOut"><LogOut :size="18"/></button>
        </template>
      </div>
    </header>

    <main id="main" tabindex="-1" class="workspace space-y-5" :data-view="view">
      <p v-if="offline" class="panel" role="alert">{{ t("offlineMode") }}</p>
      <p v-if="booting || switching" role="status">{{ t("loading") }}</p>

      <div v-if="expired && ctx" role="alert" class="rounded border border-amber-600 bg-amber-50 p-4 text-amber-900" data-test="expired">
        <p class="font-semibold">{{ t("sessionExpiredTitle") }}</p>
        <p class="mt-1 text-sm">{{ t("sessionExpiredBody") }}</p>
        <a class="mt-2 inline-block underline" href="/smartstock">{{ t("signIn") }}</a>
      </div>

      <SignIn v-if="authError" />
      <template v-else-if="booting || switching" />

      <section v-else-if="ctx && inviteToken" class="rounded border border-slate-300 bg-white p-6 dark:border-slate-700 dark:bg-slate-800" data-test="join">
        <h2 class="mb-2 text-xl font-semibold">{{ t("joinTitle") }}</h2>
        <p class="mb-3">{{ t("joinBody") }}</p>
        <div v-if="error" role="alert" class="mb-3 rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="join-error">✕ {{ t("errors." + error.code) }}</div>
        <button type="button" class="min-h-11 rounded bg-blue-700 px-4 font-medium text-white focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50" :disabled="busy || expired" data-test="join-accept" @click="acceptInvite">{{ t("joinAccept") }}</button>
      </section>

      <p v-else-if="ctx && !ctx.companies.length" role="alert">{{ t("noCompanies") }}</p>

      <div v-else-if="ctx && !companyReady && !loadingCompany" role="alert">{{ t("loadFailed") }} <button class="underline" @click="loadCompany">{{ t("retry") }}</button></div>
      <template v-else-if="ctx && companyReady">
        <aside v-if="pending && canReceive && !expired && view !== 'receiving'" class="panel" data-test="pending-receipt-reminder">
          <p>{{ t("pendingReceiptReminder") }}</p>
          <a class="inline-flex min-h-11 items-center underline" :href="formatRoute({companyId,view:'receiving'})"
            data-test="open-pending-receipt">{{ t("openPendingReceipt") }}</a>
        </aside>
        <Dashboard v-if="view === 'home'" :key="companyId" :company-id="companyId" :role="current?.role ?? ''" :views="views" :selected="dashboard"
          :movements="dashboardMovements" :movement-busy="dashboardMovementBusy" :movement-failed="dashboardMovementFailed"
          :movement-refresh-disabled="expired || offline"
          :saving="saving" :save-failed="saveFailed" @select="selectDashboard" @retry="refreshDashboardMovements" />
        <div v-if="stockFailed && (view === 'stock' || (view === 'receiving' && !receivingBalanceUnavailable))" role="alert">{{ t("loadFailed") }}
          <button type="button" class="underline" data-test="stock-read-retry" :disabled="expired || offline" @click="retryStockRead">{{ t("retry") }}</button>
        </div>
        <p v-if="joined" role="status" class="rounded border border-green-700 bg-green-50 p-3 text-green-900" data-test="joined">✓ {{ t("joinDone") }}</p>
        <template v-if="view === 'blindCount' && !expired">
          <BlindCountWorkspace v-if="canBlindCount" :key="companyId + ':' + ctx.user.login" :company-id="companyId"
            :login="ctx.user.login" :review-enabled="ctx.blind_count_review === true" @session-changed="reloadBlindCountSession" />
          <p v-else role="alert" data-test="blind-count-denied">{{ t("blindCountUnavailable") }}</p>
        </template>
        <SerialLookup v-if="canManageOrders && view === 'repairs'" :company="companyId" :key="companyId+view" />
        <AssignedFulfillment v-if="view === 'orders' && !canManageOrders && (caps.includes('pick_orders') || caps.includes('dispatch_orders'))"
          :key="companyId + ':' + ctx.user.login" :company-id="companyId" :caps="caps" />
        <Orders :initial-invoice="query.get('invoice') ?? ''" :caps="caps" :user-login="ctx.user.login" :initial-order-reference="linkedOrderReference" :initial-order-id="query.get('record') ?? undefined" v-if="view === 'orders' && canManageOrders" :key="companyId + query.toString() + (linkedOrderReference ?? '')" :initial="query.get('q') ?? ''" :status="query.get('stage') ?? ''" :company-id="companyId" :billing-required="ctx.sales_billing_required"
          :fulfillment-preview-enabled="!expired && companyReady && canManageOrders && ctx.order_fulfillment_rehearsal === true"
          :printing-allowed="!expired" :assigned-reference-issuance="ctx.assigned_pick_reference_issuance === true && !expired" @session-changed="noteSession" />
        <Pos v-if="view === 'pos' && companyReady && ctx.pos_enabled === true && !expired" :key="companyId + ':' + ctx.user.login"
          :company-id="companyId" :login="ctx.user.login" :offline="offline" @session-changed="noteSession" />
        <InterWarehouse v-if="view === 'warehouse' && companyReady && ctx.interwarehouse_transfers === true && !expired" :key="companyId + ':' + ctx.user.login"
          :company-id="companyId" :locale="locale" :login="ctx.user.login" />
        <Finance v-if="view === 'finance'" :key="companyId+query.toString()" :record="query.get('record')??''" :company-id="companyId"
          :receivables-rehearsal="!expired && ctx.company_id === companyId && ctx.receivables_rehearsal === true"
          :payables-rehearsal="!expired && ctx.company_id === companyId && ctx.payables_cutoff_rehearsal === true"
          :profitability-order="!expired && ctx.company_id === companyId ? ctx.profitability_rehearsal_order_id : undefined" />
        <Reports :user-login="ctx.user.login" v-if="view === 'reports'" :key="companyId" :company-id="companyId" :can-schedule="canManageOrders"
          :can-export-stock="companyReady && !expired && ctx.stock_document_export === true" />
        <Quotes :user-login="ctx.user.login" v-if="view === 'quotes'" :key="companyId+query.toString()" :initial="query.get('q') ?? ''" :company-id="companyId" :printing-allowed="!expired" />
        <Repairs :user-login="ctx.user.login" v-if="view === 'repairs' && canManageOrders" :key="companyId+query.toString()" :initial="query.get('q') ?? ''" :company-id="companyId" :billing-required="ctx.sales_billing_required" :printing-allowed="!expired" />
        <Catalog :user-login="ctx.user.login" :record="query.get('record')??''" :reorder="query.get('reorder')??''" v-if="view === 'catalog'" :key="companyId + query.toString()" :initial="query.get('q') ?? ''" :company-id="companyId"
          :import-review-enabled="companyReady && !expired && caps.includes('manage_catalog')" @session-changed="noteSession" />
        <Warehouse :putaway-warehouses="companyReady && !expired ? ctx.putaway_warehouses : undefined" :actor="ctx.user.login" :warehouse="query.get('warehouse') ?? ''" :shelf="query.get('shelf') ?? ''" v-if="view === 'warehouse'" :key="companyId + query.toString()" :initial="query.get('q') ?? ''" :company-id="companyId" @session-changed="noteSession" />
        <Members v-if="view === 'members'" :key="companyId" :company-id="companyId" :self-login="ctx.user.login" :can-manage-owners="caps.includes('manage_memberships')" :can-edit-profile="caps.includes('manage_company_profile')" :can-review-supplier-prices="ctx.supplier_price_review === true" @ownership-changed="refreshCapabilities(true)" />
        <section v-if="pendingSlotBlocked && canReceive && view === 'receiving'" role="alert" class="panel" data-test="pending-slot-blocked">
          <p>{{ t("pendingSlotBlocked") }}</p>
          <button type="button" class="action" :disabled="expired || !companyReady || busy"
            data-test="pending-slot-recheck" @click="recoverLocalPending">{{ t("pendingSlotRecheck") }}</button>
        </section>
        <section v-if="pending && view === 'receiving'" role="alert" class="rounded border border-amber-600 bg-amber-50 p-4 text-amber-900" data-test="pending">
          <h2 class="font-semibold">{{ t("pendingTitle") }}</h2>
          <template v-if="receiptResultCheck?.status !== 'recorded'">
            <p class="mt-1 text-sm">{{ t("pendingBody") }}</p>
          </template>
          <p v-if="receiptDiscardError" class="mt-1 text-sm" data-test="receipt-discard-error">{{ t("pendingDiscardError") }}</p>
          <p v-if="pendingCheckNotice" class="mt-1 text-sm" role="status" data-test="pending-check-notice">
            {{ t(pendingCheckNotice === "newer" ? "pendingCheckNewer" : "pendingCheckStorageBlocked") }}
          </p>
          <p v-if="pendingSku" class="mt-1 text-sm">{{ t("colSku") }}: <bdi class="code" data-test="pending-receipt-sku">{{ pendingSku }}</bdi></p>
          <p class="mt-1 text-sm"><span class="num">{{ fmt(pending.quantity) }}</span> {{ unitLabel(pending.expected_unit_code) }} · {{ shelfName(pending.location_id).warehouse }} <span class="code">{{ shelfName(pending.location_id).code }}</span></p>
          <div class="mt-2 flex flex-wrap items-center gap-2 text-sm">
            <p>{{ t("pendingOperationReference") }} <bdi class="code break-all select-all" data-test="pending-operation-reference">{{ pending.operation_ref }}</bdi></p>
            <button type="button" class="underline" data-test="copy-pending-operation-reference" @click="copyPendingReceiptReference">{{ t("copyPendingOperationReference") }}</button>
          </div>
          <p v-if="pendingReferenceCopy" class="text-sm" role="status" data-test="pending-reference-copy-status">
            {{ t(pendingReferenceCopy === "copied" ? "pendingReferenceCopied" : "pendingReferenceCopyManually") }}
          </p>
          <p v-if="receiptResultCheck" class="mt-1 text-sm" role="status" data-test="receipt-result-status">
            {{ receiptResultCheck.status === "recorded" ? t("pendingResultRecorded", { reference: receiptResultCheck.receipt.movement_id }) :
              t(receiptResultCheck.status === "unconfirmed" ? "pendingResultUnconfirmed" : "pendingResultFailed") }}
          </p>
          <div v-if="showPendingHandoff && !expired" class="mt-2 text-sm" data-test="pending-operations-handoff">
            <p>{{ t("pendingOperationsHandoff") }}</p>
            <button type="button" class="min-h-11 underline" data-test="copy-operations-handoff" @click="copyPendingHandoff">
              {{ t("copyPendingHandoff") }}
            </button>
            <p v-if="pendingHandoffCopy" role="status" data-test="pending-handoff-copy-status">
              {{ t(pendingHandoffCopy === "copied" ? "pendingHandoffCopied" : "pendingHandoffCopyManual") }}
            </p>
            <pre v-if="pendingHandoffCopy === 'manual'" class="whitespace-pre-wrap break-all select-all" data-test="pending-handoff-text">{{ pendingHandoffText }}</pre>
          </div>
          <div class="mt-3 flex flex-wrap gap-3">
            <button v-if="receiptResultCheck?.status === 'recorded'" :class="[button, 'bg-blue-700 text-white']"
              :disabled="busy || expired || receiptResultBusy" data-test="view-recorded-receipt" @click="viewRecordedReceipt">{{ t("viewRecordedReceipt") }}</button>
            <button v-else :class="[button, 'bg-blue-700 text-white']" :disabled="receiptResultBusy || busy || expired || offline"
              data-test="receipt-check-result" @click="checkPendingReceipt">{{ t(receiptResultBusy ? "loading" : "pendingCheckResult") }}</button>
          </div>
        </section>

        <section v-if="view === 'receiving'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h2 class="mb-3 text-xl font-semibold">{{ t("title") }}</h2>

          <p v-if="!canReceive" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="denied">{{ t("noReceive") }}</p>

          <div v-else-if="step === 'done' && result" role="status" class="space-y-3" data-test="done">
            <p class="font-semibold text-green-800 dark:text-green-300">✓ {{ t("receiptSaved") }}</p>
            <p v-if="receiptReadOnly" class="text-sm" data-test="receipt-read-only">{{ t("receiptReadOnly") }}</p>
            <p v-else-if="replayed" class="text-sm">{{ t("receiptReplayed") }}</p>
            <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
              <dt>{{ t("receiptRef") }}</dt><dd class="code">{{ result.movement_id }}</dd>
              <template v-if="receiptResultSku">
                <dt>{{ t("colSku") }}</dt><dd><bdi class="code" data-test="receipt-result-sku">{{ receiptResultSku }}</bdi></dd>
              </template>
              <template v-if="receiptPostingTime">
                <dt>{{ t("colWhen") }} (UTC)</dt>
                <dd><time :datetime="receiptPostingTime" data-test="receipt-posting-time">{{ when(receiptPostingTime) }}</time></dd>
              </template>
              <dt>{{ t("colShelf") }}</dt><dd>{{ shelfName(result.location_id).warehouse }} <span class="code">{{ shelfName(result.location_id).code }}</span></dd>
              <dt>{{ t("colQty") }}</dt><dd class="num">{{ fmt(result.quantity) }} {{ unitLabel(result.unit) }}</dd>
            </dl>
            <div v-if="result.serial_numbers?.length && (result.sku || product?.product_id === result.product_id)" class="flex flex-wrap gap-2">
              <LabelButton v-for="serial in result.serial_numbers" :key="serial" :title="result.sku || product!.sku" :value="serial" show-value />
            </div>
            <button :class="[button, 'bg-blue-700 text-white']" data-test="again" @click="again">{{ t("newReceipt") }}</button>
          </div>

          <form v-else novalidate class="space-y-4" @submit.prevent="step === 'form' ? toReview() : confirm()">
            <div v-if="error" role="alert" class="rounded border border-red-600 bg-red-50 p-3 text-red-900" data-test="error">
              ✕ {{ t("errors." + error.code) }}
            </div>

            <ReceiptPricing v-if="productId && selectedShelf" :key="companyId+productId+locationId"
              v-model="receiptCost" :company="companyId" :warehouse="selectedShelf.warehouse_id" :product="productId"
              :quantity="Number(quantity)" :review="step === 'review'" />
            <template v-if="step === 'form'">
              <ActiveSkuPicker :model-value="receiptProduct" @update:model-value="chooseReceiptProduct"
                :company-id="companyId" :products="products" select-exact-barcode
                @barcode-selected="quantity = ''" @barcode-rejected="quantity = ''"
                @barcode-pending="receiptBarcodePending = $event" search-test="receiving" select-test="product" :input-class="input" :button-class="button"
                :invalid="fieldErrors.product" :described-by="fieldErrors.product ? 'e-product' : undefined"
                :placeholder="t('productPlaceholder')" />
              <span v-if="fieldErrors.product" id="e-product" class="text-sm text-red-700">✕ {{ t("fieldErrors.product") }}</span>

              <p v-if="product" class="text-sm">{{ t("unit") }}: <span class="code" data-test="unit">{{ unitLabel(product.unit_code) }}</span></p>

              <fieldset>
                <legend class="font-medium">{{ t("shelf") }}</legend>
                <input v-model="shelfSearch" type="search" :class="input" :placeholder="t('shelfSearch')" :aria-label="t('shelfSearch')" data-test="shelf-search" />
                <p v-if="!locations.length" class="mt-2 text-sm" data-test="no-shelves">{{ t("noShelves") }}</p>
                <p v-else-if="!shelves.length" class="mt-2 text-sm">{{ t("noMatches") }}</p>
                <div class="mt-2 space-y-1" role="radiogroup" :aria-invalid="!!fieldErrors.shelf" aria-describedby="e-shelf">
                  <label v-for="l in shelves" :key="l.location_id" class="flex min-h-11 cursor-pointer items-center gap-3 rounded border border-slate-300 px-3 dark:border-slate-600" :class="{ 'ring-2 ring-blue-600': l.location_id === locationId }">
                    <input v-model="locationId" type="radio" name="shelf" :value="l.location_id" />
                    <span>{{ l.warehouse_name }}</span><span class="code font-semibold">{{ l.location_code }}</span>
                  </label>
                </div>
                <span v-if="fieldErrors.shelf" id="e-shelf" class="text-sm text-red-700">✕ {{ t("fieldErrors.shelf") }}</span>
              </fieldset>

              <label class="block">
                <span class="font-medium">{{ t("quantity") }}</span>
                <input v-model="quantity" inputmode="numeric" autocomplete="off" :class="[input, 'num']" :aria-invalid="!!fieldErrors.quantity" aria-describedby="e-qty" data-test="quantity" />
                <span v-if="fieldErrors.quantity" id="e-qty" class="text-sm text-red-700">✕ {{ t("fieldErrors.quantity") }}</span>
              </label>
              <SerialInput v-if="needsSerial" v-model="serialText" :quantity="Number(quantity)" :invalid="fieldErrors.serials" />
              <label v-if="needsBatch" class="block">
                <span class="font-medium">{{ t("trackingBatchNumber") }}</span>
                <input v-model="batchNumber" :class="input" maxlength="80" :aria-invalid="!!fieldErrors.batch" data-test="receipt-batch">
                <span v-if="fieldErrors.batch" class="text-sm text-red-800 dark:text-red-300">{{ t("receiptBatchError") }}</span>
              </label>

              <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="expired || busy || !!pending || pendingSlotBlocked || !receiptCost || receiptBarcodePending" data-test="review">{{ t("review") }}</button>
            </template>

            <template v-else>
              <p class="rounded bg-slate-100 p-3 dark:bg-slate-700" data-test="review-line">
                {{ t("reviewLine", { quantity: fmt(reviewedUnits ?? ""), unit: unitLabel(product?.unit_code ?? ""), sku: product?.sku ?? "", warehouse: selectedShelf?.warehouse_name ?? "", shelf: selectedShelf?.location_code ?? "" }) }}
              </p>
              <p v-if="needsBatch" class="text-sm">{{ t("trackingBatchNumber") }} · <span class="code">{{ batchNumber }}</span></p>
              <p v-if="needsSerial" class="break-words text-sm">{{ t("trackingSerialNumber") }} · <span class="code">{{ serialNumbers.join(", ") }}</span></p>
              <p v-if="receiptStorageError" role="alert" class="text-sm text-red-800 dark:text-red-300" data-test="receipt-storage-error">{{ t("receiptStorageError") }}</p>
              <div class="flex gap-3">
                <button type="submit" :class="[button, 'bg-blue-700 text-white']" :disabled="busy || offline || expired || !!pending || pendingSlotBlocked || !receiptCost" data-test="confirm">{{ busy ? t("posting") : t("confirm") }}</button>
                <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="step = 'form'">{{ t("edit") }}</button>
              </div>
            </template>
          </form>
        </section>

        <a v-if="view === 'receiving' && caps.includes('manage_catalog')" class="action" :href="formatRoute({ companyId, view: 'catalog' })">{{ t("pcSupplier") }}</a>
        <Delivery v-if="view === 'receiving' && canReceive" :key="companyId+query.toString()" :delivery="query.get('delivery') ?? ''" :initial-shelf="query.get('shelf') ?? ''" :company="companyId" :login="ctx.user.login"
          :products="products" :locations="locations" :blocked="!!pending || pendingSlotBlocked || expired || busy" @posted="refresh" />
        <AssignedPickPreview v-if="view === 'stock' && ctx.assigned_pick_preview === true && !expired"
          :key="companyId + ctx.user.login" :company-id="companyId" :login="ctx.user.login" @session-changed="noteSession" />
        <section v-if="view === 'receiving' || view === 'stock'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h2 class="mb-2 text-lg font-semibold">{{ view === "stock" ? t("stockTitle") : t("balances") }}</h2>
          <div v-if="view === 'receiving' && receivingBalanceUnavailable && stockFailed" role="alert"
            class="mb-2 text-sm" data-test="receiving-balance-error">
            <p>{{ t("receivingBalanceUnavailable") }}</p>
            <button type="button" class="action mt-1" data-test="stock-read-retry"
              :disabled="expired || offline" @click="retryStockRead">{{ t("retry") }}</button>
          </div>
          <button v-if="view === 'stock'" type="button" class="mb-2 min-h-11 rounded border border-slate-500 px-3 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="report-download" :disabled="expired || reportPending" :aria-busy="reportPending"
            :aria-describedby="filter.trim() ? 'stock-report-scope' : undefined" @click="downloadReport">{{ t("reportDownload") }}</button>
          <p v-if="view === 'stock' && filter.trim()" id="stock-report-scope" class="mb-2 subtle" data-test="stock-report-scope">{{ t("reportDownloadFullScope") }}</p>
          <p v-if="view === 'stock' && reportFailed" role="alert" class="mb-2 text-sm text-red-800 dark:text-red-300" data-test="report-error">{{ t("reportDownloadFailed") }}</p>
          <button v-if="view === 'stock'" type="button" class="mb-2 ms-2 min-h-11 rounded border border-slate-500 px-3 font-medium focus:outline-none focus:ring-2 focus:ring-blue-600" data-test="stock-refresh"
            :disabled="stockUpdating || expired || offline" @click="refreshVisibleStock">{{ t("stockRefresh") }}</button>
          <label v-if="view === 'stock'" class="stock-filter"><Search :size="18"/><input type="search" v-model="filter" @input="searchStock()" @keydown.enter.prevent="submitStockSearch" data-test="stock-filter" :aria-label="t('stockQuery')" :placeholder="t('stockQuery')" /></label>
          <p v-if="stockUpdating" role="status" class="subtle" data-test="stock-updating">{{ t("loading") }}</p>
          <Pager v-if="view === 'stock' && !stockUpdating && !stockFailed" :total="balanceTotal" :page="stockPage" @change="searchStock" />
          <p v-if="!stockFailed && !stockUpdating && balances.length < balanceTotal" class="subtle">{{ t("stockRange",{count:balances.length,total:balanceTotal}) }}</p>
          <p v-if="!stockFailed && !stockUpdating && !balances.length" class="subtle">{{ t(filter && view === 'stock' ? "stockEmpty" : "noBalances") }}</p>
          <div v-for="b in (stockFailed || stockUpdating ? [] : balances)" :key="b.product_id" class="mb-3" data-test="balance">
            <p class="balance-line"><span class="code">{{ b.sku }}</span><span>{{ t("statAvailable") }} <strong class="num">{{ fmt(b.available_quantity) }}</strong></span>
              <span>{{ t("statReserved") }} {{ fmt(b.reserved_quantity) }}</span><span>{{ t("total") }}: <span class="num" data-test="total">{{ totalFor(b) }}</span> {{ unitLabel(b.unit_code) }}</span>
              <button v-if="view === 'stock'" type="button" class="action" :disabled="expired || offline"
                :aria-label="t('viewProductMovements', { sku: b.sku })" :data-product-id="b.product_id"
                data-test="stock-product-movements" @click="filterStockMovements({ product_id: b.product_id, sku: b.sku })">{{ t("viewMovements") }}</button>
            </p>
            <table class="mt-1 w-full text-sm">
              <thead><tr class="text-start text-slate-600 dark:text-slate-300"><th class="text-start">{{ t("colShelf") }}</th><th class="text-end">{{ t("colQty") }}</th></tr></thead>
              <tbody>
                <tr v-for="l in b.locations" :key="l.location_id" class="border-t border-slate-200 dark:border-slate-700">
                  <td class="py-1"><a class="underline" :data-shelf="b.product_id+l.location_id" @click="rememberPosition" :href="stockShelfLink(l.warehouse_id,l.location_id)">{{ shelfName(l.location_id).warehouse }} <span class="code">{{ l.location_code }}</span></a></td>
                  <td class="num text-end">{{ fmt(l.quantity) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section v-if="view === 'receiving' || view === 'stock'" class="rounded border border-slate-300 bg-white p-4 dark:border-slate-700 dark:bg-slate-800" data-test="movement-history">
          <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h2 ref="movementHeading" tabindex="-1" class="text-lg font-semibold">{{ t(view === "stock" ? "stockMovements" : "movements") }}</h2>
            <button v-if="view === 'stock'" type="button" class="action" :disabled="movementBusy || expired || offline"
              data-test="movement-latest" @click="refreshStockMovements(1)">{{ t("refreshLatestMovements") }}</button>
          </div>
          <template v-if="view === 'stock'">
            <div v-if="movementProduct" class="mb-2 flex flex-wrap items-center gap-2" data-test="movement-product-filter">
              <span>{{ t("colSku") }}: <bdi class="code">{{ movementProduct.sku }}</bdi></span>
              <button type="button" class="action" :disabled="expired || offline"
                data-test="clear-movement-product" @click="filterStockMovements(null)">{{ t("allMovementProducts") }}</button>
            </div>
            <p v-if="movementBusy" role="status" class="text-sm">{{ t("loading") }}</p>
            <div v-else-if="movementFailed" role="alert">{{ t("loadFailed") }}
              <button type="button" class="underline" :disabled="expired || offline" data-test="movement-retry" @click="refreshStockMovements()">{{ t("retry") }}</button>
            </div>
            <Pager v-if="!movementFailed" :total="movementTotal" :page="movementPage" :page-size="10"
              :disabled="movementBusy || expired || offline" @change="refreshStockMovements" />
          </template>
          <div v-show="view !== 'stock' || (!movementBusy && !movementFailed)">
            <p v-if="!movements.length" class="text-sm">{{ t(view === "stock" ? "noStockMovements" : "noMovements") }}</p>
            <RecordTable v-else :key="companyId" :company="companyId" category="movements-table" :rows="movements"
              :columns="movementColumns" :identify="m=>m.movement_id" test="movement"/>
          </div>
        </section>
      </template>

      <div v-else-if="error" role="alert">{{ t("errors." + error.code) }}</div>
    </main>
  </div>
</template>
