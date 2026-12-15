<script setup lang="ts">
import LocalDate from "./LocalDate.vue";
import { useDraft } from "./useDraft";
import SectionLinks from "./SectionLinks.vue";
import WhatsAppShare from "./WhatsAppShare.vue";
import { quoteSummary } from "./whatsapp";
import ProfitMargin from "./ProfitMargin.vue";
import { lockedRate, profitAccess, type Estimate } from "./profit";
import { computed, inject, watch, onBeforeUnmount, onMounted, ref } from "vue";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { api, ApiError, type PortalContact, type Product, type QuoteSubmission, type SalesPriceList, type SalesQuote } from "./api";
import { displayDate, t } from "./i18n";
import { formatRoute } from "./route";

const props = defineProps<{ companyId: string; initial?:string; userLogin?: string }>();
const emit=defineEmits<{converted:[code?: string | null]}>();
const allowed = inject(profitAccess, undefined);
const base = ref(""), defaultCurrency = ref(""), draftRate = ref<string>();
const currency=ref(""), currencies=ref<string[]>([]);
onMounted(async()=>{
  try {
    const config=await api.currencies(props.companyId);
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
const priceListName = ref("");
const prices = ref<Record<string, string>>({});
const priceProduct = ref<SkuSelection | null>(null);
const priceSkus = ref<Record<string, string>>({});
const archivedPriceIds = ref<string[]>([]);
const archivedPrices = computed(() => new Set(archivedPriceIds.value.filter(id => id in prices.value)));
const canSavePrices = computed(() => !busy.value && !!priceListName.value.trim()
  && !!Object.keys(prices.value).length && !archivedPrices.value.size);
const price = ref("");
const quoteCustomer = ref("");
const quoteList = ref("");
const draftExpiry = ref("");
const validUntil = computed({ get: () => draftExpiry.value || today.value, set: (value: string) => { draftExpiry.value = value; } });
const quoteProduct = ref<SkuSelection | null>(null);
const quoteQuantity = ref(1);
const lookupReference = ref("");
const searchedQuote = ref<SalesQuote | null>();
const visibleQuotes = computed(() => searchedQuote.value === undefined ? data.value?.quotes ?? []
  : searchedQuote.value ? [searchedQuote.value] : []);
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
  && Number.isInteger(quoteQuantity.value) && quoteQuantity.value >= 1 && quoteQuantity.value <= 999999);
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

onMounted(() => run(async () => {
  const [sales, catalog] = await Promise.all([api.sales(props.companyId,term.value), api.catalog(props.companyId)]);
  applyBusinessDate(sales.business_date);
  try { pendingQuote.value = readPendingQuote(); }
  catch { quoteStorageError.value = "blocked"; }
  data.value = sales;
  products.value = catalog.products.filter(product => product.active);
}));

const addCustomer = () => run(async () => {
  const customer = await api.createSalesCustomer({ company_id: props.companyId, display_name: customerName.value, shipping_address: address.value, destination_country: country.value, buyer_type: buyerType.value });
  data.value!.customers.push(customer);
  quoteCustomer.value = customer.customer_id;
  customerName.value = address.value = country.value = "";
});

function selectPriceList(existing?: SalesPriceList) {
  priceListId.value = existing?.price_list_id ?? "";
  priceListName.value = existing?.title ?? "";
  prices.value = { ...existing?.prices };
  priceSkus.value = { ...existing?.product_skus };
  archivedPriceIds.value = [...(existing?.archived_product_ids ?? [])];
  priceProduct.value = null;
  price.value = "";
}

function addPrice() {
  const product = priceProduct.value;
  if (busy.value || !product || !/^\d+(\.\d{1,2})?$/.test(price.value.trim()) || Number(price.value) <= 0) return;
  prices.value[product.product_id] = price.value.trim();
  priceSkus.value[product.product_id] = product.sku;
  priceProduct.value = null;
  price.value = "";
}

const savePrices = () => {
  if (!canSavePrices.value) return;
  return run(async () => {
    const submitted = await api.saveSalesPriceList({ company_id: props.companyId, title: priceListName.value, price_list_id: priceListId.value || undefined, prices: prices.value });
    data.value!.price_lists = [...data.value!.price_lists.filter(row => row.price_list_id !== submitted.price_list_id), submitted];
    quoteList.value = submitted.price_list_id;
    selectPriceList(submitted);
  });
};

function addLine() {
  const product = quoteProduct.value;
  if (busy.value || !product || !canAddLine.value) return;
  lines.value.push({ product_id: product.product_id, sku: product.sku, quantity: quoteQuantity.value });
  quoteProduct.value = null;
  quoteQuantity.value = 1;
}

const canSaveQuote = computed(() => !busy.value && !pendingQuote.value && !!quoteCustomer.value && !!lines.value.length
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
    if (failure instanceof ApiError && !failure.uncertain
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

function clearQuoteLookup() {
  lookupReference.value = "";
  searchedQuote.value = undefined;
}

function lookupQuote() {
  const reference = lookupReference.value.trim();
  if (busy.value || !reference) return;
  return run(async () => {
    searchedQuote.value = undefined;
    try {
      searchedQuote.value = await api.getSalesQuote(props.companyId, reference);
    } catch (failure) {
      if (!(failure instanceof ApiError) || failure.code !== "quote_not_found") throw failure;
      searchedQuote.value = null;
    }
  });
}

const convert = (quote: SalesQuote) => run(async () => {
  const updated = await api.convertSalesQuote({ company_id: props.companyId, quote_id: quote.quote_id });
  emit("converted", updated.display_code);
  data.value!.quotes = data.value!.quotes.map(row => row.quote_id === updated.quote_id ? updated : row);
  if (searchedQuote.value?.quote_id === updated.quote_id) searchedQuote.value = updated;
});
let quoteViewActive = true;
onBeforeUnmount(() => { quoteViewActive = false; });
const download = (quote: SalesQuote) => run(async () => {
  const company = props.companyId;
  const { pdf_base64 } = await api.salesQuotePdf(company, quote.quote_id);
  if (!quoteViewActive || company !== props.companyId) return;
  const bytes = Uint8Array.from(atob(pdf_base64), char => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `quote-${quote.quote_id}.pdf`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
const findQuotes=()=>run(async()=>{data.value=await api.sales(props.companyId,term.value);});
const quoteDraft = useDraft(props.companyId,"quote",{quoteCustomer,quoteList,validUntil:draftExpiry,quoteProduct,quoteQuantity,lines});
</script>

<template>
  <section class="space-y-4" data-test="sales-quotes">
    <h2 class="text-xl font-semibold">{{ t("navQuotes") }}</h2>
    <p v-if="error" role="alert" class="rounded border border-red-600 p-3">{{ t("errors." + error.code) }} <span v-if="error.fields">{{ Object.values(error.fields).join(" ") }}</span></p>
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
        <div v-if="data.price_lists.length" class="flex flex-wrap gap-2">
          <button v-for="row in data.price_lists" :key="row.price_list_id" type="button" :class="button" @click="selectPriceList(row)">{{ row.title }}</button>
          <button v-if="priceListId" :class="button" type="button" @click="selectPriceList()">{{ t("quoteNewPriceList") }}</button>
        </div>
        <label>{{ t("quotePriceListName") }}<input v-model="priceListName" :class="input" maxlength="100" data-test="quote-price-list-name"></label>
        <ActiveSkuPicker v-model="priceProduct" :company-id="companyId" :products="products"
          search-test="quote-price" select-test="quote-price-product"
          :input-class="input" :button-class="button" />
        <div class="flex flex-wrap items-end gap-2">
          <label>{{ t("productSalesRate") }}<input v-model="price" inputmode="decimal" :class="input" data-test="quote-price-value"></label>
          <button type="button" :class="button" :disabled="busy || !priceProduct || !(Number(price) > 0)" data-test="quote-price-add" @click="addPrice">{{ t("quoteSetPrice") }}</button>
        </div>
        <ul v-if="Object.keys(prices).length" class="space-y-1" data-test="quote-price-lines">
          <li v-for="(amount, id) in prices" :key="id">
            {{ skuOf(id) }} · {{ amount }}
            <span v-if="archivedPrices.has(id)" class="font-medium" data-test="quote-price-archived">({{ t("archived") }})</span>
            <button type="button" class="underline" :disabled="busy" @click="delete prices[id]">{{ t("quoteRemove") }}</button>
          </li>
        </ul>
        <p v-if="archivedPrices.size" role="status" data-test="quote-price-archived-help">{{ t("quotePriceArchivedHelp") }}</p>
        <button type="button" :class="button" :disabled="!canSavePrices" data-test="quote-price-list-save" @click="savePrices">{{ t("save") }}</button>
      </div>

      <div :class="card">
        <h3 id="quoteNew" tabindex="-1" class="font-semibold">{{ t("quoteNew") }}</h3>
        <small v-if="quoteDraft" role="status">{{ t(quoteDraft) }}</small>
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
          <label>{{ t("quotePriceListName") }}<select v-model="quoteList" :class="input" data-test="quote-select-price-list"><option value="">{{ t("quoteCatalogPrice") }}</option><option v-for="row in data.price_lists" :key="row.price_list_id" :value="row.price_list_id">{{ row.title }}</option></select></label>
          <label v-if="currencies.length>1">{{ t("quickCurrency") }}<select v-model="currency" data-test="quote-currency" class="field"><option v-for="c in currencies" :key="c">{{ c }}</option></select></label>
          <label>{{ t("quoteValidUntil") }}<LocalDate v-model="validUntil" type="date" :min="today" :class="input" data-test="quote-valid-until" /></label>
        </div>
        <ActiveSkuPicker v-model="quoteProduct" :company-id="companyId" :products="products"
          :excluded-ids="stagedIds" search-test="quote" select-test="quote-product"
          :input-class="input" :button-class="button" />
        <div class="flex flex-wrap items-end gap-2">
          <label>{{ t("quantity") }}<input v-model.number="quoteQuantity" type="number" min="1" max="999999" :class="input" data-test="quote-quantity"></label>
          <button type="button" :class="button" :disabled="busy || !canAddLine" data-test="quote-line-add" @click="addLine">{{ t("quoteAddLine") }}</button>
        </div>
        <ul v-if="lines.length" class="space-y-1" data-test="quote-draft-lines"><li v-for="line in lines" :key="line.product_id">{{ line.sku }} × {{ line.quantity }} <button type="button" class="underline" @click="lines = lines.filter(row => row !== line)">{{ t("quoteRemove") }}</button></li></ul>
        <ProfitMargin v-if="allowed" :input="draftEstimate" />
        <button type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="!canSaveQuote" data-test="quote-create" @click="saveQuote">{{ t("quoteCreate") }}</button>
        </template>
      </div>

      <form :class="card" @submit.prevent="lookupQuote">
        <label>{{ t("quoteReference") }}
          <input v-model="lookupReference" :class="input" dir="ltr" autocomplete="off" maxlength="64"
            :disabled="busy" data-test="quote-lookup-reference" @input="searchedQuote = undefined" />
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
          <a v-if="quote.order_id" :href="formatRoute({ companyId, view: 'orders' }) + (quote.display_code ? '?q=' + encodeURIComponent(quote.display_code) : '')" class="underline" data-test="quote-converted">{{ t("quoteOpenOrders") }} <bdi dir="ltr">{{ quote.display_code }}</bdi></a>
          <button v-else type="button" :class="button" :disabled="busy || quote.valid_until < today" data-test="quote-convert" @click="convert(quote)">{{ t("quoteConvert") }}</button>
        </li>
      </ul>
    </template>
  </section>
</template>
