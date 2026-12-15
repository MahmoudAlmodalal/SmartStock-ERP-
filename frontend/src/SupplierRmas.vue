<script setup lang="ts">
import { ref } from "vue";
import { api, type SupplierRma } from "./api";
import { t } from "./i18n";

const props = defineProps<{ companyId: string; rows: SupplierRma[] }>();
const emit = defineEmits<{ refresh: [] }>();
const selected = ref<Record<string, string>>({});
const busy = ref(false);
const failed = ref(false);
const receipt = (row: SupplierRma) => row.options?.length === 1 ? row.options[0].receipt : selected.value[row.unit_key];
const labels = { isolated: "rmaIsolated", sent: "rmaSent", replaced: "rmaReplaced", credited: "rmaCredited" } as const;

async function advance(row: SupplierRma, status: Exclude<SupplierRma["status"], "isolated">) {
  if (busy.value) return;
  busy.value = true;
  failed.value = false;
  try {
    await api.advanceRma(props.companyId, row.unit_key, status, status === "sent" ? receipt(row) : undefined);
    row.status = status;
    const source = row.options?.find(o => o.receipt === receipt(row));
    if (source) Object.assign(row, source);
  } catch {
    failed.value = true;
  } finally {
    busy.value = false;
    emit("refresh");
  }
}
</script>

<template>
  <section class="mt-4 space-y-2 rounded border border-amber-500 p-3" data-test="supplier-rmas">
    <h3 class="font-semibold">{{ t("statQuarantine") }} · RMA</h3>
    <p v-if="failed" role="alert">{{ t("rmaFailed") }}</p>
    <article v-for="row in rows" :key="row.unit_key" class="flex flex-wrap items-center gap-2 border-t py-2 text-sm">
      <bdi class="code">{{ row.sku }} · {{ row.serial_no || row.batch_no }} × {{ row.quantity }}</bdi>
      <strong role="status">{{ t(labels[row.status]) }}</strong>
      <template v-if="row.status === 'isolated'">
        <span v-if="!row.options?.length">{{ t("rmaMissing") }}</span>
        <template v-else>
          <bdi v-if="row.options.length === 1">{{ row.options[0].supplier_name }} · {{ receipt(row) }}</bdi>
          <select v-else v-model="selected[row.unit_key]" class="field" :aria-label="t('rmaReceipt')">
            <option disabled :value="undefined">{{ t("rmaReceipt") }}</option>
            <option v-for="o in row.options" :key="o.receipt" :value="o.receipt">{{ o.supplier_name }} · {{ o.receipt }}</option>
          </select>
          <button type="button" class="action" :disabled="busy || !receipt(row)" @click="advance(row, 'sent')">{{ t("rmaSend") }}</button>
        </template>
      </template>
      <bdi v-else>{{ row.supplier_name }} · {{ row.receipt }}</bdi>
      <template v-if="row.status === 'sent'">
        <button type="button" class="action" :disabled="busy" @click="advance(row, 'replaced')">{{ t("rmaReplaced") }}</button>
        <button type="button" class="action" :disabled="busy" @click="advance(row, 'credited')">{{ t("rmaCredited") }}</button>
      </template>
    </article>
  </section>
</template>
