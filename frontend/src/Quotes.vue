<script setup lang="ts">
import LocalDate from "./LocalDate.vue";
import { useDraft } from "./useDraft";
import SectionLinks from "./SectionLinks.vue";
import WhatsAppShare from "./WhatsAppShare.vue";
import { quoteSummary } from "./whatsapp";
import ProfitMargin from "./ProfitMargin.vue";
import { lockedRate, profitAccess, type Estimate } from "./profit";
import { computed, inject, watch, onBeforeUnmount, onMounted, ref } from "vue";
import { salesPriceInput } from "./sales-price-keypad";
import { wholeUnitQuantity } from "./unit-quantity";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, ApiError, type PortalContact, type Product, type QuoteSubmission, type SalesPriceList, type SalesQuote } from "./api";
import { displayDate, locale, t } from "./i18n";
import { formatRoute } from "./route";

const props = defineProps<{ companyId: string; initial?:string; userLogin?: string }>();
const emit=defineEmits<{converted:[code?: string | null]}>();
const allowed = inject(profitAccess, undefined);
const base = ref(""), defaultCurrency = ref(""), draftRate = ref<string>();
const currency=ref(""), currencies=ref<string[]>([]);
onMounted(async()=>{
  try {
    const config=await api.currencies(props.companyId);
    if (!Array.isArray(config?.currencies)) return;
    base.value = config.base_currency;
    defaultCurrency.value = config.sales_currency;
    currencies.value=config.currencies;
    if(config.currencies.length>1)currency.value=config.sales_currency;
  } catch { /* Existing base currency quotes remain available. */ }
});
const sellingCurrency = computed(() => currency.value || defaultCurrency.value);
watch(sellingCurrency, async (code, _, onCleanup) => {
  draftRate.value = undefined;
  if (!allowed?.value || !code) return;
  if (code === base.value) { draftRate.value = "1"; return; }
  let stale = false;
  onCleanup(() => { stale = true; });
  try {
    const info = await api.currencies(props.companyId, code);
    if (!stale) draftRate.value = info.rate;
  } catch { /* Leave the estimate unavailable without blocking the quote. */ }
});
const term=ref(props.initial??"");
const card = "panel space-y-3";
const input = "field";
const button = "action";
const today = ref("");
const data = ref<Awaited<ReturnType<typeof api.sales>>>();
const products = ref<Product[]>([]);
const busy = ref(false);
const error = ref<ApiError>();
const customerName = ref("");
const address = ref("");
const country = ref("");
const buyerType = ref<"b2b" | "b2c">("b2b");
const priceListId = ref("");
const priceListRevision = ref<string>();
const priceListConflict = ref(false);
const priceListReadMismatch = ref(false);
const priceListReadUnavailable = ref(false);
type PriceSaveAttempt = { id: string; title?: string; prices?: Record<string, string> };
const pendingPriceSave = ref<PriceSaveAttempt | null>(null);
const priceSaveKey = "smartstock:pending-price-list:" + JSON.stringify([props.companyId, props.userLogin ?? ""]);
const priceSaveStorageError = ref(false);
const priceListReadAfterReload = ref(false);
function clearPriceSaveMarker() {
  try {
    sessionStorage.removeItem(priceSaveKey);
    priceSaveStorageError.value = false;
    return true;
  } catch {
    priceSaveStorageError.value = true;
    return false;
  }
}
const priceListName = ref("");
const prices = ref<Record<string, string>>({});
const priceProduct = ref<SkuSelection | null>(null);
const priceSkus = ref<Record<string, string>>({});
const archivedPriceIds = ref<string[]>([]);
const archivedPrices = computed(() => new Set(archivedPriceIds.value.filter(id => id in prices.value)));
// Match the server's existing limit for distinct price overrides, not the catalog size.
const PRICE_LIST_LIMIT = 200;
const priceCount = computed(() => Object.keys(prices.value).length);
const canSavePrices = computed(() => !busy.value && !pendingPriceSave.value && !priceSaveStorageError.value && !priceListConflict.value && !!priceListName.value.trim()
  && priceCount.value > 0 && priceCount.value <= PRICE_LIST_LIMIT && !archivedPrices.value.size);
const price = ref("");
const normalizedPrice = computed(() => salesPriceInput(price.value));
const canStagePrice = computed(() => !!priceProduct.value && (priceCount.value < PRICE_LIST_LIMIT
  || Object.hasOwn(prices.value, priceProduct.value.product_id)));
const quoteCustomer = ref("");
const quoteList = ref("");
const proposedQuoteList = ref<string | null>(null);
const draftExpiry = ref("");
const validUntil = computed({ get: () => draftExpiry.value || today.value, set: (value: string) => { draftExpiry.value = value; } });
const quoteProduct = ref<SkuSelection | null>(null);
// Keep existing workspace drafts numeric. An invalid edit is saved as zero
// so a restored form asks for re-entry instead of guessing a quantity.
const quoteQuantity = ref(1);
const quantityEdit = ref<{ raw: string; units: number } | null>(null);
const quoteQuantityText = computed({
  get: () => quantityEdit.value?.units === quoteQuantity.value
    ? quantityEdit.value.raw : quoteQuantity.value > 0 ? String(quoteQuantity.value) : "",
  set: (raw: string) => {
    const value = wholeUnitQuantity(raw);
    const units = value !== null && value >= 1 && value <= 999999 ? value : 0;
    quantityEdit.value = { raw, units };
    quoteQuantity.value = units;
  },
});
const validQuoteQuantity = computed(() => Number.isInteger(quoteQuantity.value) &&
  quoteQuantity.value >= 1 && quoteQuantity.value <= 999999);
const lookupReference = ref("");
const searchedQuote = ref<SalesQuote | null>();
const lookupUnverified = ref(false);
const visibleQuotes = computed(() => lookupUnverified.value ? [] :
  searchedQuote.value === undefined ? data.value?.quotes ?? [] : searchedQuote.value ? [searchedQuote.value] : []);
const portalCustomer = ref("");
const portalUser = ref("");
const portalContacts = ref<PortalContact[]>([]);
type DraftLine = { product_id: string; sku: string; quantity: number };
type PendingQuote = { request: QuoteSubmission & { operation_ref: string }; draft: DraftLine[] };
const lines = ref<DraftLine[]>([]);
const draftEstimate = computed<Estimate>(() => {
  const prices = data.value?.price_lists.find(list => list.price_list_id === quoteList.value)?.prices;
  return {
    rate: draftRate.value, currency: sellingCurrency.value,
    lines: lines.value.map(({product_id, quantity}) => {
      const product = data.value?.pricing?.[product_id];
      return {quantity, cost: product?.cost, price: prices?.[product_id] ?? product?.price};
    }),
  };
});
function savedEstimate(quote: SalesQuote): Estimate {
  return {
    rate: lockedRate(quote, base.value), net: quote.total, currency: quote.currency,
    lines: quote.lines.map(l => ({quantity: l.quantity, cost: data.value?.pricing?.[l.product_id]?.cost})),
  };
}
const draftRows = ref<HTMLUListElement>();
const unavailableDraftLine = computed(() => {
  const failure = error.value;
  if (failure?.code !== "validation_error" || !failure.fields?.lines || !failure.fields.product_id) return undefined;
  return lines.value.find(line => line.product_id === failure.fields?.product_id);
});
watch(unavailableDraftLine, line => {
  if (line) draftRows.value?.querySelector<HTMLElement>('[data-test="quote-line-unavailable"]')?.focus();
}, { flush: "post" });
function removeDraftLine(line: DraftLine) {
  if (busy.value || lineEdit.value || pendingQuote.value) return;
  if (line.product_id === unavailableDraftLine.value?.product_id) error.value = undefined;
  lines.value = lines.value.filter(row => row.product_id !== line.product_id);
}
const lineEdit = ref<{ productId: string; raw: string }>();
const lineEditUnits = computed(() => {
  const units = wholeUnitQuantity(lineEdit.value?.raw ?? "");
  return units !== null && units >= 1 && units <= 999999 ? units : null;
});
function editDraftLine(line: DraftLine) {
  if (busy.value || pendingQuote.value || lineEdit.value) return;
  lineEdit.value = { productId: line.product_id, raw: String(line.quantity) };
}
function confirmLineEdit() {
  const edit = lineEdit.value;
  const units = lineEditUnits.value;
  if (busy.value || pendingQuote.value || !edit || units === null) return;
  lines.value = lines.value.map(line => line.product_id === edit.productId ? { ...line, quantity: units } : line);
  lineEdit.value = undefined;
}
const pendingQuote = ref<PendingQuote | null>(null);
const quoteStorageError = ref<"blocked" | "cleanup" | null>(null);
const resolvedQuote = ref<"saved" | "rejected" | null>(null);
const quoteKey = `smartstock:pending-quote:${props.companyId}:${props.userLogin ?? ""}`;

function readPendingQuote(): PendingQuote | null {
  const value = JSON.parse(sessionStorage.getItem(quoteKey) ?? "null") as PendingQuote | null;
  if (value && (value.request?.company_id !== props.companyId
    || typeof value.request.operation_ref !== "string" || !Array.isArray(value.request.lines)
    || !Array.isArray(value.draft))) throw new Error("Invalid pending quote.");
  return value;
}
const stagedIds = computed(() => lines.value.map(line => line.product_id));
const canAddLine = computed(() => !!quoteProduct.value && lines.value.length < 20
  && !stagedIds.value.includes(quoteProduct.value.product_id)
  && validQuoteQuantity.value);
const skuOf = (id: string) => priceSkus.value[id] ?? products.value.find(p => p.product_id === id)?.sku ?? id;
const customerOf = (id: string) => data.value?.customers.find(row => row.customer_id === id)?.display_name ?? "";
async function loadPortalContacts() {
  portalContacts.value = [];
  if (portalCustomer.value) portalContacts.value = (await api.portalStaffAccess(props.companyId, portalCustomer.value)).contacts;
}
const savePortalContact = (user: string, active: boolean) => run(async () => {
  await api.setPortalAccess({ company_id: props.companyId, customer_id: portalCustomer.value, user, active });
  portalUser.value = "";
  await loadPortalContacts();
});

async function run(action: () => Promise<void>) {
  busy.value = true;
  error.value = undefined;
  try {
    await action();
  } catch (failure) {
    error.value = failure as ApiError;
  } finally {
    busy.value = false;
  }
}

function applyBusinessDate(date: string) {
  today.value = date;
  if (!validUntil.value || validUntil.value < date) validUntil.value = date;
}

const initialAccessDenied = computed(() => !data.value && !!error.value &&
  ([401, 403].includes(error.value.status) ||
    ["authentication_required", "permission_denied", "company_inactive"].includes(error.value.code)));
const canRetryLists = computed(() => !data.value && !initialAccessDenied.value && !!error.value &&
  (!(error.value instanceof ApiError) || error.value.uncertain || error.value.status >= 500));

function loadLists() {
  if (busy.value || data.value) return;
  return run(async () => {
    const [sales, catalog] = await Promise.all([api.sales(props.companyId, term.value), api.catalog(props.companyId)]);
    applyBusinessDate(sales.business_date);
    data.value = sales;
    products.value = catalog.products.filter(product => product.active);
  });
}

onMounted(() => {
  try {
    const id = sessionStorage.getItem(priceSaveKey);
    if (id && /^[0-9a-z-]{1,64}$/i.test(id)) pendingPriceSave.value = { id };
  } catch { priceSaveStorageError.value = true; }
  try { pendingQuote.value = readPendingQuote(); }
  catch { quoteStorageError.value = "blocked"; }
  void loadLists();
});

const addCustomer = () => run(async () => {
  const customer = await api.createSalesCustomer({ company_id: props.companyId, display_name: customerName.value, shipping_address: address.value, destination_country: country.value, buyer_type: buyerType.value });
  data.value!.customers.push(customer);
  quoteCustomer.value = customer.customer_id;
  customerName.value = address.value = country.value = "";
});

function selectPriceList(existing?: SalesPriceList) {
  priceListReadAfterReload.value = false;
  priceListId.value = existing?.price_list_id ?? "";
  priceListRevision.value = existing?.revision;
  priceListConflict.value = false;
  priceListReadMismatch.value = false;
  priceListName.value = existing?.title ?? "";
  prices.value = { ...existing?.prices };
  priceSkus.value = { ...existing?.product_skus };
  archivedPriceIds.value = [...(existing?.archived_product_ids ?? [])];
  priceProduct.value = null;
  price.value = "";
}

function addPrice() {
  const product = priceProduct.value;
  const exact = normalizedPrice.value;
  if (busy.value || !product || !canStagePrice.value || exact === null) return;
  prices.value[product.product_id] = exact;
  priceSkus.value[product.product_id] = product.sku;
  priceProduct.value = null;
  price.value = "";
}

const savePrices = () => {
  if (!canSavePrices.value) return;
  const attempt = { id: priceListId.value, title: priceListName.value.trim(), prices: { ...prices.value } };
  return run(async () => {
    if (attempt.id) {
      try {
        // Only the opaque list identifier survives a reload, not the draft.
        sessionStorage.setItem(priceSaveKey, attempt.id);
      } catch {
        priceSaveStorageError.value = true;
        return;
      }
    }
    try {
      const submitted = await api.saveSalesPriceList({ company_id: props.companyId, title: attempt.title,
        price_list_id: attempt.id || undefined, expected_revision: priceListRevision.value, prices: attempt.prices });
      data.value!.price_lists = [...data.value!.price_lists.filter(row => row.price_list_id !== submitted.price_list_id), submitted];
      if (attempt.id && !clearPriceSaveMarker()) { pendingPriceSave.value = attempt; return; }
      selectPriceList(submitted);
    } catch (failure) {
      if (attempt.id && failure instanceof ApiError && (failure.uncertain || failure.status >= 500)) {
        pendingPriceSave.value = attempt;
        return;
      }
      if (attempt.id && !clearPriceSaveMarker()) { pendingPriceSave.value = attempt; return; }
      if ((failure as ApiError).code !== "idempotency_conflict") throw failure;
      priceListConflict.value = true;
    }
  });
};

// Compare normalized decimal strings, never binary floats. The operator can
// review a different saved list, but this read never sends another write.
function priceFingerprint(prices: Record<string, string>) {
  return JSON.stringify(Object.keys(prices).sort().map(id => {
    const exact = salesPriceInput(prices[id]);
    if (exact === null) return [id, null];
    const [whole, cents = ""] = exact.split(".");
    return [id, whole.replace(/^0+(?=\d)/, "") + "." + cents.padEnd(2, "0")];
  }));
}

const checkPriceSave = () => {
  const attempt = pendingPriceSave.value;
  if (!attempt || busy.value) return;
  return run(async () => {
    priceListReadUnavailable.value = false;
    let latest: SalesPriceList;
    try {
      latest = await api.salesPriceList(props.companyId, attempt.id);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 404 && failure.code === "quote_not_found") {
        priceListReadUnavailable.value = true;
        // Remove the stale choice without silently changing an open quote draft.
        data.value!.price_lists = data.value!.price_lists.filter(row => row.price_list_id !== attempt.id);
        return;
      }
      throw failure;
    }
    if (latest.price_list_id !== attempt.id || !latest.revision) throw new ApiError("unknown", 500, "Unexpected price list.");
    if (!clearPriceSaveMarker()) return;
    if (attempt.prices && (latest.title !== attempt.title || priceFingerprint(latest.prices) !== priceFingerprint(attempt.prices))) {
      pendingPriceSave.value = null;
      priceListReadMismatch.value = true;
      priceListConflict.value = true;
      return;
    }
    data.value!.price_lists = [...data.value!.price_lists.filter(row => row.price_list_id !== attempt.id), latest];
    pendingPriceSave.value = null;
    selectPriceList(latest);
    priceListReadAfterReload.value = !attempt.prices;
  });
};

const discardUnavailablePriceSave = () => {
  if (busy.value || !pendingPriceSave.value || !priceListReadUnavailable.value) return;
  if (!clearPriceSaveMarker()) return;
  pendingPriceSave.value = null;
  priceListReadUnavailable.value = false;
  selectPriceList();
};

const reloadPriceList = () => {
  const listId = priceListId.value;
  if (!listId || busy.value || !priceListConflict.value) return;
  return run(async () => {
    const latest = await api.salesPriceList(props.companyId, listId);
    if (latest.price_list_id !== listId || !latest.revision) throw new ApiError("unknown", 500, "Unexpected price list.");
    data.value!.price_lists = data.value!.price_lists.map(row => row.price_list_id === listId ? latest : row);
    selectPriceList(latest);
  });
};

function addLine() {
  const product = quoteProduct.value;
  if (busy.value || !product || !canAddLine.value) return;
  lines.value.push({ product_id: product.product_id, sku: product.sku, quantity: quoteQuantity.value });
  quoteProduct.value = null;
  quantityEdit.value = null;
  quoteQuantity.value = 1;
}

const selectedQuotePriceList = computed(() => data.value?.price_lists.find(list => list.price_list_id === quoteList.value));
const unavailableQuoteList = computed(() => !!quoteList.value && !!data.value && !selectedQuotePriceList.value);
function quoteLineUsesOverride(productId: string) {
  const list = selectedQuotePriceList.value;
  return !!list && Object.hasOwn(list.prices, productId);
}
function requestQuoteList(event: Event) {
  const select = event.target as HTMLSelectElement;
  const next = select.value;
  select.value = quoteList.value;
  if (busy.value || pendingQuote.value || next === quoteList.value) return;
  if (next && !data.value?.price_lists.some(list => list.price_list_id === next)) return;
  if (lines.value.length) proposedQuoteList.value = next;
  else quoteList.value = next;
}

function confirmQuoteList() {
  const next = proposedQuoteList.value;
  if (next === null || busy.value || pendingQuote.value) return;
  if (next && !data.value?.price_lists.some(list => list.price_list_id === next)) return;
  quoteList.value = next;
  proposedQuoteList.value = null;
}

const canSaveQuote = computed(() => !busy.value && !pendingQuote.value && proposedQuoteList.value === null && !lineEdit.value && !unavailableQuoteList.value && !!quoteCustomer.value && !!lines.value.length
  && !!today.value && !!validUntil.value && validUntil.value >= today.value);

function clearPendingQuote(attempt: PendingQuote) {
  try {
    const saved = readPendingQuote();
    if (saved && saved.request.operation_ref !== attempt.request.operation_ref) {
      pendingQuote.value = saved;
    } else {
      if (saved) {
        try { sessionStorage.removeItem(quoteKey); }
        catch { sessionStorage.setItem(quoteKey, "null"); }
      }
      pendingQuote.value = null;
    }
    resolvedQuote.value = null;
    quoteStorageError.value = null;
  } catch {
    // Do not show this as an unknown outcome, or offer to resend a resolved write.
    quoteStorageError.value = "cleanup";
  }
}

function retryQuoteCleanup() {
  if (busy.value || !pendingQuote.value || !resolvedQuote.value) return;
  clearPendingQuote(pendingQuote.value);
}

const submitQuote = (attempt: PendingQuote) => run(async () => {
  let quote: SalesQuote;
  try {
    quote = await api.createSalesQuote(attempt.request);
    if (!quote?.quote_id) throw new ApiError("server", 502, "Missing quote confirmation.");
  } catch (failure) {
    // A structured server error does not prove the quote was rejected before the save.
    if (failure instanceof ApiError && !failure.uncertain && failure.status < 500
      && !["idempotency_conflict", "permission_denied", "authentication_required"].includes(failure.code)) {
      quoteCustomer.value = attempt.request.customer_id;
      quoteList.value = attempt.request.price_list_id ?? "";
      validUntil.value = attempt.request.valid_until;
      lines.value = attempt.draft;
      resolvedQuote.value = "rejected";
      clearPendingQuote(attempt);
      if (failure.code === "validation_error" && failure.fields?.valid_until) {
        const sales = await api.sales(props.companyId).catch(() => undefined);
        if (sales) applyBusinessDate(sales.business_date);
      }
    }
    throw failure;
  }
  data.value!.quotes = [quote, ...data.value!.quotes.filter(row => row.quote_id !== quote.quote_id)];
  clearQuoteLookup();
  lines.value = [];
  resolvedQuote.value = "saved";
  clearPendingQuote(attempt);
});

function saveQuote() {
  if (!canSaveQuote.value) return;
  quoteStorageError.value = null;
  const draft = lines.value.map(line => ({ ...line }));
  const attempt: PendingQuote = {
    draft,
    request: {
      company_id: props.companyId, customer_id: quoteCustomer.value, price_list_id: quoteList.value || undefined,
      valid_until: validUntil.value, ...(currency.value?{currency:currency.value}:{}), operation_ref: crypto.randomUUID(),
      lines: draft.map(({ product_id, quantity }) => ({ product_id, quantity })),
    },
  };
  try {
    // Never replace an unresolved operation, including one restored from the browser.
    const saved = readPendingQuote();
    if (saved) { pendingQuote.value = saved; return; }
    sessionStorage.setItem(quoteKey, JSON.stringify(attempt));
  } catch {
    quoteStorageError.value = "blocked";
    return;
  }
  pendingQuote.value = attempt;
  return submitQuote(attempt);
}

function retryQuote() {
  if (busy.value || !pendingQuote.value || resolvedQuote.value) return;
  quoteStorageError.value = null;
  return submitQuote(pendingQuote.value);
}

function resetQuoteLookup() {
  searchedQuote.value = undefined;
  lookupUnverified.value = false;
}

function clearQuoteLookup() {
  lookupReference.value = "";
  resetQuoteLookup();
}

function lookupQuote() {
  const reference = lookupReference.value.trim();
  if (busy.value || !reference) return;
  return run(async () => {
    searchedQuote.value = undefined;
    lookupUnverified.value = true;
    try {
      searchedQuote.value = await api.getSalesQuote(props.companyId, reference);
      lookupUnverified.value = false;
    } catch (failure) {
      if (!(failure instanceof ApiError) || failure.code !== "quote_not_found") throw failure;
      searchedQuote.value = null;
      lookupUnverified.value = false;
    }
  });
}

const conversionChecks = ref(new Set<string>());
const conversionStorageIssue = ref("");
const conversionKeyPrefix = "smartstock:pending-quote-conversion:" + JSON.stringify([props.companyId, props.userLogin ?? ""]) + ":";

onMounted(() => {
  try {
    for (let index = 0; index < sessionStorage.length; index++) {
      const key = sessionStorage.key(index);
      if (!key?.startsWith(conversionKeyPrefix) || sessionStorage.getItem(key) !== "1") continue;
      const id = key.slice(conversionKeyPrefix.length);
      if (/^[a-z0-9-]{1,64}$/i.test(id)) conversionChecks.value.add(id);
    }
  } catch { /* Preserve existing markers if storage cannot be read. */ }
});

function beginConversion(id: string) {
  const key = conversionKeyPrefix + id;
  conversionStorageIssue.value = "";
  try {
    // Preserve an earlier unknown outcome and persist the check before sending.
    if (sessionStorage.getItem(key) === "1") {
      conversionChecks.value.add(id);
      return false;
    }
    sessionStorage.setItem(key, "1");
    conversionChecks.value.add(id);
    return true;
  } catch {
    conversionStorageIssue.value = id;
    return false;
  }
}

function finishConversionCheck(id: string) {
  try {
    sessionStorage.removeItem(conversionKeyPrefix + id);
    conversionStorageIssue.value = "";
    conversionChecks.value.delete(id);
  } catch {
    // A confirmed order still opens normally; an uncleared marker remains read-only.
    conversionStorageIssue.value = id;
  }
}

function applyConvertedQuote(updated: SalesQuote) {
  emit("converted", updated.display_code);
  if (data.value) data.value.quotes = data.value.quotes.map(row => row.quote_id === updated.quote_id ? updated : row);
  if (searchedQuote.value?.quote_id === updated.quote_id) searchedQuote.value = updated;
}

async function readConvertedOrder(company: string, id: string) {
  const result = await api.getSalesQuote(company, id);
  if (!quoteViewActive || company !== props.companyId) return false;
  if (result?.quote_id !== id) throw new ApiError("server", 502, "The converted quote could not be verified.");
  finishConversionCheck(id);
  if (!result.order_id) return false;
  applyConvertedQuote(result);
  return true;
}

const convert = (quote: SalesQuote) => {
  if (busy.value || conversionChecks.value.has(quote.quote_id) || !beginConversion(quote.quote_id)) return;
  return run(async () => {
    const company = props.companyId;
    try {
      const updated = await api.convertSalesQuote({ company_id: company, quote_id: quote.quote_id });
      if (!quoteViewActive || company !== props.companyId) return;
      if (updated?.quote_id !== quote.quote_id || !updated.order_id) {
        throw new ApiError("server", 502, "The conversion confirmation did not match the requested quote.");
      }
      applyConvertedQuote(updated);
      finishConversionCheck(quote.quote_id);
    } catch (failure) {
      if (!quoteViewActive || company !== props.companyId) return;
      if (failure instanceof ApiError && !failure.uncertain && failure.status < 500) {
        finishConversionCheck(quote.quote_id);
        throw failure;
      }
      if (!await readConvertedOrder(company, quote.quote_id)) throw failure;
    }
  });
};

function checkConvertedOrder(quote: SalesQuote) {
  if (busy.value || !conversionChecks.value.has(quote.quote_id)) return;
  return run(async () => { await readConvertedOrder(props.companyId, quote.quote_id); });
}
let quoteViewActive = true;
onBeforeUnmount(() => { quoteViewActive = false; });
const download = (quote: SalesQuote) => run(async () => {
  const company = props.companyId;
  const language = locale.value;
  const { pdf_base64 } = await api.salesQuotePdf(company, quote.quote_id, language);
  if (!quoteViewActive || company !== props.companyId || language !== locale.value) return;
  const bytes = Uint8Array.from(atob(pdf_base64), char => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `quote-${quote.quote_id}.pdf`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
const findQuotes = () => run(async () => {
  data.value = await api.sales(props.companyId, term.value);
  clearQuoteLookup();
});
const { status: quoteDraft, canRetryRead, retryRead } = useDraft(props.companyId,"quote",{quoteCustomer,quoteList,validUntil:draftExpiry,quoteProduct,quoteQuantity,lines});
</script>

<template>
  <section class="space-y-4" data-test="sales-quotes">
    <h2 class="text-xl font-semibold">{{ t("navQuotes") }}</h2>
    <p v-if="error?.code === 'invoice_rate_missing'" role="alert" class="rounded border border-red-600 p-3" data-test="quote-missing-sales-price">
      {{ error.fields?.sku ? t("quoteMissingSalesPriceSku", { sku: error.fields.sku }) : t("quoteMissingSalesPrice") }}
    </p>
    <p v-else-if="unavailableDraftLine" role="alert" class="rounded border border-red-600 p-3" data-test="quote-unavailable-draft-sku">
      {{ t("quoteUnavailableDraftSku", { sku: unavailableDraftLine.sku }) }}
    </p>
    <p v-else-if="error" role="alert" class="rounded border border-red-600 p-3">{{ t(canRetryLists ? "loadFailed" : "errors." + error.code) }} <span v-if="error.fields">{{ Object.values(error.fields).join(" ") }}</span></p>
    <template v-if="!data && !initialAccessDenied">
      <div v-if="pendingQuote" class="panel space-y-2" data-test="quote-recovery-waiting">
        <p role="status">{{ t("quotePendingLists") }}</p>
        <ul><li v-for="line in pendingQuote.draft" :key="line.product_id">{{ line.sku }} × {{ line.quantity }}</li></ul>
      </div>
      <p v-if="busy && !pendingQuote" role="status">{{ t("loading") }}</p>
      <button v-if="canRetryLists" type="button" :class="button" :disabled="busy"
        data-test="quote-lists-retry" @click="loadLists">{{ t("quoteReloadLists") }}</button>
    </template>
    <template v-if="data">
      <SectionLinks :sections="['quoteAddCustomer', 'quotePriceLists', 'quoteNew']" />
      <form :class="card" @submit.prevent="addCustomer">
        <h3 id="quoteAddCustomer" tabindex="-1" class="font-semibold">{{ t("quoteAddCustomer") }}</h3>
        <div class="grid gap-3 sm:grid-cols-2">
          <label>{{ t("billingName") }}<input v-model="customerName" :class="input" maxlength="140" required data-test="quote-customer-name"></label>
          <label>{{ t("billingBuyerType") }}<select v-model="buyerType" :class="input"><option value="b2b">{{ t("billingBusiness") }}</option><option value="b2c">{{ t("billingConsumer") }}</option></select></label>
          <label>{{ t("quoteAddress") }}<textarea v-model="address" :class="input" maxlength="600" rows="2" required data-test="quote-customer-address"></textarea></label>
          <label>{{ t("billingCountry") }}<input v-model="country" :class="input" maxlength="2" pattern="[A-Za-z]{2}" required data-test="quote-customer-country"></label>
        </div>
        <button :class="button" :disabled="busy" data-test="quote-customer-save">{{ t("save") }}</button>
      </form>

      <form v-if="data.customers.length" :class="card" data-test="portal-contacts" @submit.prevent="savePortalContact(portalUser.trim(), true)">
        <h3 class="font-semibold">{{ t("portalManageAccess") }}</h3>
        <label>{{ t("quoteCustomer") }}
          <select v-model="portalCustomer" :class="input" :disabled="busy" required @change="run(loadPortalContacts)">
            <option value="">–</option>
            <option v-for="customer in data.customers" :key="customer.customer_id" :value="customer.customer_id">{{ customer.display_name }}</option>
          </select>
        </label>
        <template v-if="portalCustomer">
          <label>{{ t("portalWebsiteUser") }}<input v-model="portalUser" type="email" :class="input" maxlength="140" required></label>
          <button :class="button" :disabled="busy">{{ t("portalGrant") }}</button>
          <ul class="space-y-2">
            <li v-for="contact in portalContacts" :key="contact.grant_id" class="flex flex-wrap items-center gap-2">
              <span>{{ contact.user }}</span>
              <button type="button" :class="button" :disabled="busy" @click="savePortalContact(contact.user, !contact.active)">{{ t(contact.active ? "portalRevoke" : "portalGrant") }}</button>
            </li>
          </ul>
        </template>
      </form>

      <div :class="card">
        <h3 id="quotePriceLists" tabindex="-1" class="font-semibold">{{ t("quotePriceLists") }}</h3>
        <p v-if="priceSaveStorageError" role="alert" data-test="price-list-save-storage">{{ t("priceListSaveStorage") }}</p>
        <p v-if="priceListReadAfterReload" role="status" data-test="price-list-save-review">{{ t("priceListSaveReview") }}</p>
        <p v-if="pendingPriceSave" role="alert" data-test="price-list-save-pending">{{ t(priceListReadUnavailable ? "priceListReadUnavailable" : "priceListSavePending") }}</p>
        <button v-if="pendingPriceSave && priceListReadUnavailable" type="button" :class="button" :disabled="busy" data-test="price-list-discard-unavailable" @click="discardUnavailablePriceSave">{{ t("priceListDiscardUnavailable") }}</button>
        <button v-if="pendingPriceSave" type="button" :class="button" :disabled="busy" data-test="price-list-check-save" @click="checkPriceSave">{{ t("priceListCheckSave") }}</button>
        <fieldset class="min-w-0 space-y-2" aria-labelledby="quotePriceLists" :disabled="busy || !!pendingPriceSave" :aria-busy="busy" data-test="quote-price-fieldset">
          <div v-if="data.price_lists.length" class="flex flex-wrap gap-2">
            <button v-for="row in data.price_lists" :key="row.price_list_id" type="button" :class="button" @click="selectPriceList(row)">{{ row.title }}</button>
            <button v-if="priceListId" :class="button" type="button" @click="selectPriceList()">{{ t("quoteNewPriceList") }}</button>
          </div>
          <p v-if="priceListConflict" role="alert" class="text-red-800 dark:text-red-300" data-test="price-list-conflict">{{ t(priceListReadMismatch ? "priceListReadMismatch" : "priceListConflict") }}</p>
          <button v-if="priceListConflict" type="button" :class="button" :disabled="busy" data-test="price-list-reload" @click="reloadPriceList">{{ t("productEditLoadLatest") }}</button>
          <label>{{ t("quotePriceListName") }}<input v-model="priceListName" :class="input" maxlength="100" data-test="quote-price-list-name"></label>
          <ActiveSkuPicker v-model="priceProduct" :company-id="companyId" :products="products"
            search-test="quote-price" select-test="quote-price-product"
            :input-class="input" :button-class="button" />
          <div class="flex flex-wrap items-end gap-2">
            <label>{{ t("productSalesRate") }}
              <input v-model="price" inputmode="decimal" dir="ltr" :class="input" :aria-invalid="price !== '' && normalizedPrice === null" data-test="quote-price-value">
              <span v-if="price !== '' && normalizedPrice === null" class="block text-sm text-red-800 dark:text-red-300">{{ t("quoteInvalidPrice") }}</span>
            </label>
            <button type="button" :class="button" :disabled="busy || !canStagePrice || normalizedPrice === null" data-test="quote-price-add" @click="addPrice">{{ t("quoteSetPrice") }}</button>
          </div>
          <p role="status" class="text-sm" data-test="quote-price-count">{{ t("priceListCount", { count: priceCount, limit: PRICE_LIST_LIMIT }) }}</p>
          <p v-if="priceCount >= PRICE_LIST_LIMIT" class="text-sm text-amber-800 dark:text-amber-200" data-test="quote-price-limit">{{ t("priceListLimit") }}</p>
          <ul v-if="priceCount" class="space-y-1" data-test="quote-price-lines">
            <li v-for="(amount, id) in prices" :key="id">
              {{ skuOf(id) }} · {{ amount }}
              <span v-if="archivedPrices.has(id)" class="font-medium" data-test="quote-price-archived">({{ t("archived") }})</span>
              <button type="button" class="underline" :disabled="busy" @click="delete prices[id]">{{ t("quoteRemove") }}</button>
            </li>
          </ul>
          <p v-if="archivedPrices.size" role="status" data-test="quote-price-archived-help">{{ t("quotePriceArchivedHelp") }}</p>
          <button type="button" :class="button" :disabled="!canSavePrices" data-test="quote-price-list-save" @click="savePrices">{{ t("save") }}</button>
        </fieldset>
      </div>

      <div :class="card">
        <h3 id="quoteNew" tabindex="-1" class="font-semibold">{{ t("quoteNew") }}</h3>
        <small v-if="quoteDraft" role="status">{{ t(quoteDraft) }}</small>
    <button v-if="canRetryRead" type="button" :class="button" data-test="quotes-draft-retry" @click="retryRead">{{ t("draftReloadSaved") }}</button>
        <p v-if="quoteStorageError" role="alert" data-test="quote-storage-error">{{ t(quoteStorageError === "cleanup" ? "quoteCleanupError" : "quoteStorageError") }}</p>
        <div v-if="pendingQuote && resolvedQuote" class="space-y-2" data-test="quote-resolved">
          <p role="status">{{ t(resolvedQuote === "saved" ? "quoteSavedBeforeCleanup" : "quoteRejectedBeforeCleanup") }}</p>
          <button type="button" :class="button" :disabled="busy" data-test="quote-retry-cleanup" @click="retryQuoteCleanup">{{ t("quoteRetryCleanup") }}</button>
        </div>
        <div v-else-if="pendingQuote" class="space-y-2" data-test="quote-pending">
          <p role="status">{{ t("quotePending") }}</p>
          <ul><li v-for="line in pendingQuote.draft" :key="line.product_id">{{ line.sku }} × {{ line.quantity }}</li></ul>
          <button type="button" :class="button" :disabled="busy" data-test="quote-retry" @click="retryQuote">{{ t("quoteRetry") }}</button>
        </div>
        <template v-else>
        <div class="grid gap-3 sm:grid-cols-3">
          <label>{{ t("quoteCustomer") }}<select v-model="quoteCustomer" :class="input" data-test="quote-select-customer"><option value="">–</option><option v-for="customer in data.customers" :key="customer.customer_id" :value="customer.customer_id">{{ customer.display_name }} · {{ customer.destination_country }}</option></select></label>
          <label>{{ t("quotePriceListName") }}<select :value="quoteList" :disabled="busy || proposedQuoteList !== null" @change="requestQuoteList" :class="input" data-test="quote-select-price-list"><option v-if="unavailableQuoteList" :value="quoteList" disabled>{{ t("quoteListUnavailable") }}</option><option value="">{{ t("quoteCatalogPrice") }}</option><option v-for="row in data.price_lists" :key="row.price_list_id" :value="row.price_list_id">{{ row.title }}</option></select></label>
          <label v-if="currencies.length>1">{{ t("quickCurrency") }}<select v-model="currency" data-test="quote-currency" class="field"><option v-for="c in currencies" :key="c">{{ c }}</option></select></label>
          <label>{{ t("quoteValidUntil") }}<LocalDate v-model="validUntil" type="date" :min="today" :class="input" data-test="quote-valid-until" /></label>
        </div>
        <ActiveSkuPicker v-model="quoteProduct" :company-id="companyId" :products="products"
          :excluded-ids="stagedIds" search-test="quote" select-test="quote-product"
          :input-class="input" :button-class="button" />
        <div class="flex flex-wrap items-end gap-2">
          <label>{{ t("quantity") }}
            <input v-model="quoteQuantityText" type="text" inputmode="numeric" dir="ltr" :class="input"
              :aria-invalid="!validQuoteQuantity" data-test="quote-quantity">
            <span v-if="!validQuoteQuantity" class="block text-sm text-red-800 dark:text-red-300">{{ t("quoteWholeQuantity") }}</span>
          </label>
          <button type="button" :class="button" :disabled="busy || !canAddLine" data-test="quote-line-add" @click="addLine">{{ t("quoteAddLine") }}</button>
        </div>
        <ul v-if="lines.length" ref="draftRows" class="space-y-1" data-test="quote-draft-lines">
          <li v-for="line in lines" :key="line.product_id"
            :tabindex="unavailableDraftLine?.product_id === line.product_id ? -1 : undefined"
            :data-test="unavailableDraftLine?.product_id === line.product_id ? 'quote-line-unavailable' : undefined"
            :class="{ 'rounded border border-red-600 p-2': unavailableDraftLine?.product_id === line.product_id }">
            {{ line.sku }} × {{ line.quantity }}
            <span v-if="unavailableDraftLine?.product_id === line.product_id" class="text-sm font-semibold">
              {{ t("quoteUnavailableLine") }}
            </span>
            <span v-if="!unavailableQuoteList" class="text-sm" data-test="quote-line-price-source">
              {{ quoteLineUsesOverride(line.product_id) ? t("quoteLineListPrice") : t("quoteCatalogPrice") }}
            </span>
            <div v-if="lineEdit?.productId === line.product_id" class="flex flex-wrap gap-2">
              <label>{{ t("quantity") }} <input v-model="lineEdit.raw" type="text" inputmode="numeric" dir="ltr"
                :class="input" :aria-invalid="lineEditUnits === null" data-test="quote-line-edit-units" /></label>
              <span v-if="lineEditUnits === null" role="status">{{ t("quoteWholeQuantity") }}</span>
              <button type="button" :class="button" :disabled="busy || lineEditUnits === null" data-test="quote-line-apply" @click="confirmLineEdit">{{ t("quoteApplyQuantity") }}</button>
              <button type="button" :class="button" data-test="quote-line-cancel-edit" @click="lineEdit = undefined">{{ t("cancel") }}</button>
            </div>
            <button v-else type="button" class="underline" :disabled="busy || !!lineEdit" data-test="quote-line-edit" @click="editDraftLine(line)">{{ t("quoteEditQuantity") }}</button>
            <button type="button" class="underline" :disabled="busy || !!lineEdit" data-test="quote-line-remove" @click="removeDraftLine(line)">{{ t("quoteRemove") }}</button>
          </li>
        </ul>
        <p v-if="lines.length && selectedQuotePriceList" class="text-sm">{{ t("quoteCatalogFallback") }}</p>
        <div v-if="proposedQuoteList !== null" class="space-y-2" data-test="quote-source-review">
          <p role="status">{{ t("quoteSourceReview") }}</p>
          <button type="button" :class="button" :disabled="busy" data-test="quote-source-confirm" @click="confirmQuoteList">{{ t("quoteSourceConfirm") }}</button>
          <button type="button" :class="button" :disabled="busy" data-test="quote-source-cancel" @click="proposedQuoteList = null">{{ t("cancel") }}</button>
        </div>
        <p v-if="unavailableQuoteList" role="alert" data-test="quote-list-unavailable">{{ t("quoteListUnavailableHelp") }}</p>
        <ProfitMargin v-if="allowed" :input="draftEstimate" />
        <button type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="!canSaveQuote" data-test="quote-create" @click="saveQuote">{{ t("quoteCreate") }}</button>
        </template>
      </div>

      <form :class="card" @submit.prevent="lookupQuote">
        <label>{{ t("quoteReference") }}
          <input v-model="lookupReference" :class="input" dir="ltr" autocomplete="off" maxlength="64"
            :disabled="busy" data-test="quote-lookup-reference" @input="resetQuoteLookup" />
        </label>
        <div class="flex flex-wrap gap-2">
          <button :class="button" :disabled="busy || !lookupReference.trim()" data-test="quote-lookup-submit">{{ t("quoteFind") }}</button>
          <button v-if="lookupReference" type="button" :class="button" :disabled="busy"
            data-test="quote-lookup-clear" @click="clearQuoteLookup">{{ t("quoteShowRecent") }}</button>
        </div>
        <p v-if="searchedQuote === null" role="status" data-test="quote-lookup-empty">{{ t("quoteLookupEmpty") }}</p>
      </form>
      <form class="flex gap-2" @submit.prevent="findQuotes">
        <input class="field" type="search" :aria-label="t('recordSearch')" v-model="term" :placeholder="t('recordSearch')"/>
        <button class="action" :disabled="busy">{{ t("manufacturingSearch") }}</button>
      </form>
      <p v-if="term && !data.quotes.length">{{ t("noRecords") }}</p>
      <ul class="space-y-3">
        <li v-for="quote in visibleQuotes" :key="quote.quote_id" :class="card" data-test="quote-result">
          <p class="font-medium">{{ customerOf(quote.customer_id) }} · {{ quote.total }} {{ quote.currency }}</p>
          <ProfitMargin v-if="allowed" :input="savedEstimate(quote)" />
          <p>{{ t("quoteReference") }}: <bdi dir="ltr" data-test="quote-reference">{{ quote.quote_id }}</bdi></p>
          <p>{{ t("quoteValidUntil") }} {{ displayDate(quote.valid_until) }}</p>
          <ul><li v-for="line in quote.lines" :key="line.product_id">{{ line.sku }} × {{ line.quantity }} · {{ line.unit_price }} {{ quote.currency }}</li></ul>
          <WhatsAppShare class="me-2" :disabled="busy" :summary="quoteSummary(quote, today)"
            :phone="data.customers.find(c => c.customer_id === quote.customer_id)?.phone" />
          <button type="button" :class="[button, 'me-2']" :disabled="busy" data-test="quote-pdf" @click="download(quote)">{{ t("quoteDownload") }}</button>
          <a v-if="quote.order_id" :href="formatRoute({ companyId, view: 'orders', orderReference: quote.display_code ? undefined : quote.quote_id }) + (quote.display_code ? '?q=' + encodeURIComponent(quote.display_code) : '')" class="underline" data-test="quote-converted">{{ t("quoteOpenOrders") }}<bdi v-if="quote.display_code" dir="ltr"> {{ quote.display_code }}</bdi></a>
          <button v-else-if="conversionChecks.has(quote.quote_id)" type="button" :class="button" :disabled="busy"
            data-test="quote-conversion-readback" @click="checkConvertedOrder(quote)">{{ t("quoteCheckOrder") }}</button>
          <button v-else type="button" :class="button" :disabled="busy || quote.valid_until < today" data-test="quote-convert" @click="convert(quote)">{{ t("quoteConvert") }}</button>
          <p v-if="conversionStorageIssue === quote.quote_id && !quote.order_id" role="alert"
            data-test="quote-conversion-storage-error">{{ t("quoteConversionRecoveryStorage") }}</p>
        </li>
      </ul>
    </template>
  </section>
</template>
