<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { api, ApiError, type Product, type ReorderRule, type Supplier } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; coverageRevision: number; products: Product[]; suppliers: Supplier[]; input: string; button: string }>();
const emit = defineEmits<{ draft: [] }>();
const rules = ref<ReorderRule[]>([]);
const opened = ref(false);
const busy = ref(false);
const refreshing = ref(false);
const refreshError = ref(false);
let readRevision = 0;
const error = ref<ApiError | null>(null);
const product = ref("");
const supplier = ref("");
const minimum = ref(0);
const target = ref(1);
const lead = ref(0);
const references = new Map<string, string>();

async function refresh() {
  const revision = ++readRevision;
  refreshing.value = true;
  refreshError.value = false;
  try {
    const { rules: latest } = await api.reorderRules(props.companyId);
    if (revision !== readRevision) return false;
    rules.value = latest;
    return true;
  } catch {
    if (revision === readRevision) refreshError.value = true;
    return false;
  } finally {
    if (revision === readRevision) refreshing.value = false;
  }
}
watch(() => props.coverageRevision, () => { if (opened.value) void refresh(); });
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

function choose(id: string) {
  product.value = id;
  const rule = rules.value.find((r) => r.product_id === id);
  supplier.value = rule?.supplier ? rule.supplier_id : "";
  minimum.value = rule?.minimum ?? 0;
  target.value = rule?.target ?? 1;
  lead.value = rule?.lead_days ?? 0;
}

const save = (remove = false) => run(async () => {
  const body = { company_id: props.companyId, product_id: product.value };
  await api.setReorderRule(remove ? { ...body, supplier_id: null } : {
    ...body, supplier_id: supplier.value, minimum: minimum.value, target: target.value, lead_days: lead.value,
  });
  if (await refresh()) choose(product.value);
});

const draft = (rule: ReorderRule) => {
  if (busy.value || refreshing.value || refreshError.value) return;
  return run(async () => {
    const key = JSON.stringify([rule.product_id, rule.supplier_id, rule.suggested]);
    const reference = references.get(key) ?? crypto.randomUUID();
    references.set(key, reference);
    try {
      await api.createReorderDraft({
        company_id: props.companyId, product_id: rule.product_id, supplier_id: rule.supplier_id,
        quantity: rule.suggested, operation_reference: reference,
      });
    } catch (e) {
      if (e instanceof ApiError && e.code === "reorder_changed") {
        references.delete(key);
        await refresh();
      }
      throw e;
    }
    references.delete(key);
    emit("draft");
    await refresh();
  });
};
</script>

<template>
  <section class="space-y-3" data-test="replenishment" :aria-busy="refreshing">
    <button type="button" :class="[button, 'border border-slate-500']" :aria-expanded="opened" @click="toggle">{{ t("reorderTitle") }}</button>
    <template v-if="opened">
      <p v-if="error" role="alert" class="text-red-800 dark:text-red-300">{{ t('errors.' + error.code) }}</p>
      <form class="grid gap-2 sm:grid-cols-2" @submit.prevent="save()">
        <label>{{ t("colSku") }}
          <select v-model="product" :class="input" required @change="choose(product)">
            <option value="">–</option>
            <option v-for="p in products.filter((entry) => entry.active)" :key="p.product_id" :value="p.product_id">{{ p.sku }}</option>
          </select>
        </label>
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
          <button :class="[button, 'border border-slate-500']" :disabled="busy">{{ t("save") }}</button>
          <button v-if="rules.some((r) => r.product_id === product)" type="button" :class="[button, 'border border-slate-500']" :disabled="busy" @click="save(true)">{{ t("reorderRemove") }}</button>
        </div>
      </form>
      <p v-if="refreshing" role="status">{{ t("loading") }}</p>
      <div v-else-if="refreshError" class="space-y-2" data-test="replenishment-refresh-error">
        <p role="alert">{{ t("reorderRefreshError") }}</p>
        <button type="button" :class="[button, 'border border-slate-500']" :disabled="busy" data-test="replenishment-retry" @click="refresh">{{ t("retry") }}</button>
      </div>
      <ul v-else class="space-y-2">
        <li v-for="rule in rules" :key="rule.product_id" class="flex flex-wrap items-center gap-2 text-sm">
          <button type="button" :class="[button, 'border border-slate-500 code']" @click="choose(rule.product_id)">{{ rule.sku }}</button>
          <span data-test="replenishment-coverage">{{ rule.supplier || t("reorderSupplierInactive") }} · {{ t("reorderCoverage", { available: rule.available, incoming: rule.incoming }) }}</span>
          <button v-if="rule.suggested" type="button" :class="[button, 'bg-blue-700 text-white']" :disabled="busy" @click="draft(rule)">{{ t("reorderCreate", { qty: rule.suggested }) }}</button>
        </li>
      </ul>
    </template>
  </section>
</template>
