<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { api, ApiError, type SupplierPayableChoices, type SupplierPayableSnapshot } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string }>();
const choices = ref<SupplierPayableChoices["suppliers"]>([]);
const search = ref("");
const supplier = ref("");
const cutoff = ref("");
const siteDay = ref("");
const listed = ref(false);
const more = ref(false);
const listing = ref(false);
const reading = ref(false);
const unavailable = ref(false);
const listError = ref(false);
const readError = ref<"loadFailed" | "payablesRehearsal.reviewNative">();
const snapshot = ref<SupplierPayableSnapshot>();
let active = true;
let listRevision = 0, readRevision = 0;

const validText = (value: unknown) => typeof value === "string" && value.trim().length > 0;
const validCurrency = (value: unknown) => typeof value === "string" && /^[A-Z]{3}$/.test(value);
const validMoney = (value: unknown) => typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
function validDay(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value + "T00:00:00Z");
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

const ageBandOrder = ["current", "days1to30", "days31to60", "days61to90", "daysOver90"] as const;
const dayStamp = (day: string) => Date.parse(day + "T00:00:00Z");
const invoiceBands = computed(() => {
  const value = snapshot.value;
  if (!value) return [];
  const end = dayStamp(value.as_of);
  const groups = ageBandOrder.map(band => ({
    band, rows: [] as { bill: SupplierPayableSnapshot["invoices"][number]; days: number }[],
  }));
  for (const bill of value.invoices) {
    // These are verified site calendar dates, not client instants.
    const days = Math.max(0, (end - dayStamp(bill.due_date)) / 86400000);
    const band = days === 0 ? 0 : days <= 30 ? 1 : days <= 60 ? 2 : days <= 90 ? 3 : 4;
    groups[band].rows.push({ bill, days });
  }
  return groups.filter(group => group.rows.length);
});

const canRead = computed(() => !unavailable.value && !listing.value && !reading.value &&
  choices.value.some(row => row.supplier_id === supplier.value) && validDay(cutoff.value) && cutoff.value <= siteDay.value);

function revokeIfDenied(reason: unknown) {
  if (reason instanceof ApiError && ([401, 403].includes(reason.status) || reason.code === "payables_cutoff_unavailable")) {
    unavailable.value = true;
    choices.value = [];
    supplier.value = cutoff.value = siteDay.value = "";
    snapshot.value = undefined;
  }
}

function invalidateSnapshot() {
  readRevision++;
  reading.value = false;
  snapshot.value = undefined;
  readError.value = undefined;
}
watch([supplier, cutoff], invalidateSnapshot, { flush: "sync" });

async function loadOptions() {
  if (!active || unavailable.value || listing.value) return;
  const revision = ++listRevision, company = props.companyId;
  const current = () => active && company === props.companyId && revision === listRevision;
  const term = search.value.trim(), previous = supplier.value;
  listing.value = true;
  listed.value = more.value = listError.value = false;
  invalidateSnapshot();
  choices.value = [];
  supplier.value = "";
  try {
    const result = await api.supplierPayablesChoices(company, term);
    if (!current()) return;
    if (result?.company_id !== company || result.search !== term || !validDay(result.business_date)
      || typeof result.has_more !== "boolean" || !Array.isArray(result.suppliers)
      || result.suppliers.some(row => !row || !validText(row.supplier_id) || !validText(row.display_name))
      || new Set(result.suppliers.map(row => row.supplier_id)).size !== result.suppliers.length) {
      throw Error("Mismatched fixture supplier list");
    }
    choices.value = result.suppliers;
    if (previous && choices.value.some(row => row.supplier_id === previous)) supplier.value = previous;
    siteDay.value = result.business_date;
    if (!validDay(cutoff.value) || cutoff.value > siteDay.value) cutoff.value = siteDay.value;
    more.value = result.has_more;
    listed.value = true;
  } catch (error) {
    if (current()) {
      listError.value = true;
      revokeIfDenied(error);
    }
  } finally {
    if (current()) listing.value = false;
  }
}

async function read() {
  if (!active || !canRead.value) return;
  const revision = ++readRevision, company = props.companyId, id = supplier.value, day = cutoff.value;
  const current = () => active && company === props.companyId && revision === readRevision;
  const validRow = (row: { voucher: string; currency: string } | null) => row && validText(row.voucher) && validCurrency(row.currency);
  reading.value = true;
  snapshot.value = undefined;
  readError.value = undefined;
  try {
    const value = await api.supplierPayablesSnapshot(company, id, day);
    if (!current()) return;
    if (value?.company_id !== company || value.supplier_id !== id || value.as_of !== day
      || !Array.isArray(value.invoices) || !value.invoices.every(row => validRow(row) && validDay(row.due_date)
        && [row.billed, row.allocated_payments, row.allocated_credits, row.outstanding].every(validMoney))
      || !Array.isArray(value.unallocated_advances) || !value.unallocated_advances.every(row => validRow(row) && validMoney(row.unused))
      || !Array.isArray(value.unallocated_credit_notes)
      || !value.unallocated_credit_notes.every(row => validRow(row) && validText(row.invoice)
        && row.invoice !== row.voucher && validMoney(row.unused) && /[1-9]/.test(row.unused))
      || new Set(value.unallocated_credit_notes.map(row => row.voucher)).size !== value.unallocated_credit_notes.length
      || value.unallocated_credit_notes.some(row => value.invoices.some(bill => bill.voucher === row.voucher))) {
      throw Error("Mismatched fixture supplier snapshot");
    }
    snapshot.value = value;
  } catch (error) {
    if (current()) {
      readError.value = error instanceof ApiError && error.code === "payables_cutoff_unverified"
        ? "payablesRehearsal.reviewNative" : "loadFailed";
      revokeIfDenied(error);
    }
  } finally {
    if (current()) reading.value = false;
  }
}

watch(() => props.companyId, () => {
  listRevision++;
  invalidateSnapshot();
  choices.value = [];
  supplier.value = cutoff.value = siteDay.value = search.value = "";
  listing.value = listed.value = more.value = listError.value = unavailable.value = false;
  void loadOptions();
}, { flush: "sync" });
onMounted(() => void loadOptions());
onBeforeUnmount(() => { active = false; });
</script>

<template>
  <section class="panel space-y-3" data-test="supplier-payables-rehearsal">
    <h3 class="font-semibold">{{ t("payablesRehearsal.title") }}</h3>
    <p>{{ t("payablesRehearsal.readOnly") }}</p>
    <p v-if="unavailable" role="alert">{{ t("payablesRehearsal.unavailable") }}</p>
    <template v-else>
      <form class="flex flex-wrap items-end gap-2" @submit.prevent="loadOptions">
        <label>{{ t("payablesRehearsal.search") }}
          <input class="field" v-model="search" type="search" maxlength="80" data-test="payables-search" />
        </label>
        <button type="submit" class="action" :disabled="listing" data-test="payables-search-submit">{{ t(listError ? "retry" : "payablesRehearsal.search") }}</button>
      </form>
      <p v-if="listing || reading" role="status">{{ t("loading") }}</p>
      <p v-if="listError" role="alert">{{ t("loadFailed") }}</p>
      <p v-else-if="listed && !choices.length" role="status">{{ t("payablesRehearsal.noneFound") }}</p>
      <p v-if="more" role="status">{{ t("payablesRehearsal.more") }}</p>
      <form v-if="choices.length" class="flex flex-wrap items-end gap-2" @submit.prevent="read">
        <label>{{ t("payablesRehearsal.choose") }}
          <select class="field" v-model="supplier" data-test="payables-supplier">
            <option value="">{{ t("payablesRehearsal.choose") }}</option>
            <option v-for="item in choices" :key="item.supplier_id" :value="item.supplier_id">{{ item.display_name }}</option>
          </select>
        </label>
        <label>{{ t("receivablesRehearsal.asOf") }}
          <input class="field" v-model="cutoff" type="date" :max="siteDay" data-test="payables-cutoff" />
        </label>
        <button type="submit" class="action" :disabled="!canRead" data-test="payables-read">{{ t("payablesRehearsal.read") }}</button>
      </form>
      <p v-if="readError" role="alert" data-test="payables-read-error">{{ t(readError) }}</p>
      <div v-if="snapshot" class="space-y-3" data-test="payables-result">
        <p>{{ t("receivablesRehearsal.asOf") }} <bdi dir="ltr">{{ snapshot.as_of }}</bdi></p>
        <section>
          <h4 class="font-medium">{{ t("payablesRehearsal.bills") }}</h4>
          <p v-if="!snapshot.invoices.length">{{ t("receivablesRehearsal.none") }}</p>
          <div v-else class="space-y-3">
            <section v-for="group in invoiceBands" :key="group.band" data-test="payables-band" :data-band="group.band">
              <h5 class="font-medium">{{ t("receivablesRehearsal." + group.band) }}</h5>
              <ul class="space-y-2">
                <li v-for="{ bill, days } in group.rows" :key="bill.voucher" data-test="payables-invoice">
                  <p class="flex flex-wrap gap-x-2">
                    <bdi class="break-all">{{ bill.voucher }}</bdi>
                    <span>{{ t("receivablesRehearsal.due") }} <bdi dir="ltr">{{ bill.due_date }}</bdi></span>
                    <span data-test="payables-days-overdue" :data-days="days">{{ t("receivablesRehearsal.daysOverdue", { days }) }}</span>
                  </p>
                  <dl class="flex flex-wrap gap-x-5 gap-y-1 text-sm">
                    <div><dt>{{ t("receivablesRehearsal.billed") }}</dt><dd><bdi dir="ltr">{{ bill.billed }} {{ bill.currency }}</bdi></dd></div>
                    <div><dt>{{ t("receivablesRehearsal.appliedPayments") }}</dt><dd><bdi dir="ltr">{{ bill.allocated_payments }} {{ bill.currency }}</bdi></dd></div>
                    <div><dt>{{ t("receivablesRehearsal.appliedCredits") }}</dt><dd><bdi dir="ltr">{{ bill.allocated_credits }} {{ bill.currency }}</bdi></dd></div>
                    <div><dt>{{ t("receivablesRehearsal.outstanding") }}</dt><dd><bdi dir="ltr">{{ bill.outstanding }} {{ bill.currency }}</bdi></dd></div>
                  </dl>
                </li>
              </ul>
            </section>
          </div>
        </section>
        <section data-test="payables-unused-credits">
          <h4 class="font-medium">{{ t("payablesRehearsal.unusedCredits") }}</h4>
          <p v-if="!snapshot.unallocated_credit_notes.length">{{ t("receivablesRehearsal.none") }}</p>
          <ul v-else class="space-y-2">
            <li v-for="credit in snapshot.unallocated_credit_notes" :key="credit.voucher" data-test="payables-credit">
              <p class="flex flex-wrap gap-x-2">
                <bdi class="break-all">{{ credit.voucher }}</bdi>
                <span>{{ t("receivablesRehearsal.originalInvoice") }} <bdi class="break-all">{{ credit.invoice }}</bdi></span>
                <bdi dir="ltr">{{ credit.unused }} {{ credit.currency }}</bdi>
              </p>
            </li>
          </ul>
        </section>
        <section>
          <h4 class="font-medium">{{ t("payablesRehearsal.advances") }}</h4>
          <p v-if="!snapshot.unallocated_advances.length">{{ t("receivablesRehearsal.none") }}</p>
          <ul v-else>
            <li v-for="advance in snapshot.unallocated_advances" :key="advance.voucher" data-test="payables-advance">
              <bdi class="break-all">{{ advance.voucher }}</bdi> · <bdi dir="ltr">{{ advance.unused }} {{ advance.currency }}</bdi>
            </li>
          </ul>
        </section>
      </div>
    </template>
  </section>
</template>
