<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { api, ApiError, type Product, type ReorderRule, type Supplier } from "./api";
import ActiveSkuPicker, { type SkuSelection } from "./ActiveSkuPicker.vue";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; userLogin: string; coverageRevision: number; products: Product[]; suppliers: Supplier[]; input: string; button: string }>();
const emit = defineEmits<{ draft: [] }>();
const rules = ref<ReorderRule[]>([]);
const busy = ref(false);
const refreshing = ref(false);
const refreshError = ref(false);
const ruleReadbackProduct = ref("");
let readRevision = 0;
const error = ref<ApiError | null>(null);
const product = shallowRef<SkuSelection | null>(null);
const supplier = ref("");
const minimum = ref(0);
const target = ref(1);
const lead = ref(0);
type ReorderRequest = Parameters<typeof api.createReorderDraft>[0];
type ReorderAttempt = { request: ReorderRequest; sku: string };
const draftKey = "smartstock:pending-reorder-draft:" + JSON.stringify([props.companyId, props.userLogin]);
function readAttempt(): ReorderAttempt | null {
  try {
    const saved: ReorderAttempt | null = JSON.parse(sessionStorage.getItem(draftKey) ?? "null");
    const request = saved?.request;
    if (request?.company_id === props.companyId && typeof request.product_id === "string" &&
        typeof request.supplier_id === "string" && typeof request.operation_reference === "string" &&
        Number.isInteger(request.quantity) && request.quantity > 0 && typeof saved?.sku === "string") return saved;
  } catch { /* A new attempt needs readable storage before it can be sent. */ }
  return null;
}
const pending = ref(readAttempt());
const opened = ref(!!pending.value);
const savedDraft = ref(false);
const storageError = ref(false);
const draftConflict = ref(false);
function clearAttempt(attempt: ReorderAttempt) {
  pending.value = null;
  try {
    if (readAttempt()?.request.operation_reference === attempt.request.operation_reference) sessionStorage.removeItem(draftKey);
  } catch { /* The same reference cannot create another draft. */ }
}

async function refresh() {
  const revision = ++readRevision;
  refreshing.value = true;
  refreshError.value = false;
  try {
    const { rules: latest } = await api.reorderRules(props.companyId);
    if (revision !== readRevision) return false;
    rules.value = latest;
    if (ruleReadbackProduct.value) {
      if (product.value?.product_id === ruleReadbackProduct.value) loadRuleFields(ruleReadbackProduct.value);
      ruleReadbackProduct.value = "";
    }
    return true;
  } catch {
    if (revision === readRevision) refreshError.value = true;
    return false;
  } finally {
    if (revision === readRevision) refreshing.value = false;
  }
}
watch(() => props.coverageRevision, () => { if (opened.value) void refresh(); });
onMounted(() => { if (opened.value) void refresh(); });
onBeforeUnmount(() => { ++readRevision; });

async function run(action: () => Promise<unknown>) {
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

function toggle() {
  opened.value = !opened.value;
  if (opened.value) void refresh();
  else ++readRevision;
}

function loadRuleFields(id: string | undefined) {
  const rule = rules.value.find((r) => r.product_id === id);
  supplier.value = rule?.supplier ? rule.supplier_id : "";
  minimum.value = rule?.minimum ?? 0;
  target.value = rule?.target ?? 1;
  lead.value = rule?.lead_days ?? 0;
}

watch(() => product.value?.product_id, loadRuleFields, { flush: "sync" });
function chooseRule(rule: ReorderRule) {
  if (product.value?.product_id === rule.product_id) {
    loadRuleFields(rule.product_id);
  } else {
    product.value = props.products.find(entry => entry.product_id === rule.product_id) ??
      { product_id: rule.product_id, sku: rule.sku };
  }
}

function save(remove = false) {
  const productId = product.value?.product_id;
  if (!productId || busy.value || refreshing.value || refreshError.value) return;
  return run(async () => {
    const body = { company_id: props.companyId, product_id: productId };
    await api.setReorderRule(remove ? { ...body, supplier_id: null } : {
      ...body, supplier_id: supplier.value, minimum: minimum.value, target: target.value, lead_days: lead.value,
    });
    ruleReadbackProduct.value = productId;
    await refresh();
  });
}

async function postDraft(attempt: ReorderAttempt, retry: boolean) {
  if (busy.value || refreshing.value) return;
  savedDraft.value = false;
  draftConflict.value = false;
  await run(async () => {
    try {
      const saved = await api.createReorderDraft(attempt.request);
      if (!saved?.order_id) throw new ApiError("server", 0, "The draft acknowledgement did not identify an order.");
    } catch (failure) {
      const issue = failure instanceof ApiError ? failure : new ApiError("server", 0, "The draft acknowledgement could not be read.");
      const changed = issue.code === "reorder_changed";
      draftConflict.value = issue.code === "idempotency_conflict";
      // Reorder_changed is decisive even on retries: the API looks up the
      // original operation before it checks whether the suggestion changed.
      if (changed || draftConflict.value || (!retry && !issue.uncertain)) clearAttempt(attempt);
      if (changed || draftConflict.value) await refresh();
      if (!draftConflict.value) throw issue;
      return;
    }
    clearAttempt(attempt);
    savedDraft.value = true;
    emit("draft");
    await refresh();
  });
}
function draft(rule: ReorderRule) {
  if (busy.value || refreshing.value || refreshError.value || pending.value) return;
  storageError.value = false;
  const attempt: ReorderAttempt = { sku: rule.sku, request: {
    company_id: props.companyId, product_id: rule.product_id, supplier_id: rule.supplier_id,
    quantity: rule.suggested, operation_reference: crypto.randomUUID(),
  } };
  try {
    sessionStorage.setItem(draftKey, JSON.stringify(attempt));
  } catch {
    storageError.value = true;
    return;
  }
  pending.value = attempt;
  return postDraft(attempt, false);
}
const retryDraft = () => pending.value && postDraft(pending.value, true);
</script>

<template>
  <section class="space-y-3" data-test="replenishment" :aria-busy="refreshing">
    <button type="button" :class="[button, 'border border-slate-500']" :aria-expanded="opened" @click="toggle">{{ t("reorderTitle") }}</button>
    <template v-if="opened">
      <p v-if="storageError" role="alert" data-test="reorder-draft-storage-error">{{ t("supplierDraftStorageError") }}</p>
      <p v-if="draftConflict" role="alert">{{ t("supplierDraftConflict") }}</p>
      <div v-if="pending && !busy" class="space-y-2" data-test="reorder-draft-pending">
        <p role="status">{{ t("supplierDraftPending") }} <bdi>{{ pending.sku }} × {{ pending.request.quantity }}</bdi></p>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="refreshing" data-test="reorder-draft-retry" @click="retryDraft">{{ t("pendingRetry") }}</button>
      </div>
      <p v-if="savedDraft" role="status" data-test="reorder-draft-saved">{{ t("supplierDraftSaved") }}</p>
      <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t('errors.' + error.code) }}</p>
      <form @submit.prevent="save()">
        <fieldset class="grid gap-2 sm:grid-cols-2" :disabled="busy || refreshing || refreshError">
          <div class="space-y-2 sm:col-span-2">
            <ActiveSkuPicker v-model="product" :company-id="companyId" :products="products" required
              :input-class="input" :button-class="button" search-test="reorder" select-test="reorder-product" />
          </div>
          <label>{{ t("supplierName") }}
            <select v-model="supplier" :class="input" required>
              <option value="">–</option>
              <option v-for="s in suppliers" :key="s.supplier_id" :value="s.supplier_id">{{ s.name }}</option>
            </select>
          </label>
          <label>{{ t("reorderMinimum") }}<input v-model.number="minimum" :class="input" type="number" min="0" max="999999" step="1" required></label>
          <label>{{ t("reorderTarget") }}<input v-model.number="target" :class="input" type="number" :min="minimum + 1" max="1000000" step="1" required></label>
          <label>{{ t("reorderLead") }}<input v-model.number="lead" :class="input" type="number" min="0" max="365" step="1" required></label>
          <div class="flex items-end gap-2">
            <button :class="[button, 'border border-slate-500']">{{ t("save") }}</button>
            <button v-if="rules.some((r) => r.product_id === product?.product_id)" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="save(true)">{{ t("reorderRemove") }}</button>
          </div>
        </fieldset>
      </form>
      <p v-if="refreshing" role="status">{{ t("loading") }}</p>
      <div v-else-if="refreshError" class="space-y-2" data-test="replenishment-refresh-error">
        <p role="alert">{{ t(ruleReadbackProduct ? "reorderRuleSavedRefresh" : "reorderRefreshError") }}</p>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="replenishment-retry" @click="refresh">{{ t("retry") }}</button>
      </div>
      <ul v-else class="space-y-2">
        <li v-for="rule in rules" :key="rule.product_id" class="flex flex-wrap items-center gap-2 text-sm">
          <button type="button" :class="[button, 'border border-slate-500 code']" :disabled="busy" @click="chooseRule(rule)">{{ rule.sku }}</button>
          <span data-test="replenishment-coverage">{{ rule.supplier || t("reorderSupplierInactive") }} · {{ t("reorderCoverage", { available: rule.available, incoming: rule.incoming }) }}</span>
          <button v-if="rule.suggested && !pending" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="busy" @click="draft(rule)">{{ t("reorderCreate", { qty: rule.suggested }) }}</button>
        </li>
      </ul>
    </template>
  </section>
</template>
