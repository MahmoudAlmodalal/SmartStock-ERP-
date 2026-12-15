<script setup lang="ts">
import { ref, watch } from "vue";
import { api, ApiError, type Warranty } from "./api";
import { displayDate, t } from "./i18n";
const props = defineProps<{company:string; scanned?:string}>();
const serial = ref(""), result = ref<Warranty>(), error = ref(""), busy = ref(false);
let sequence = 0;
async function lookup() {
  const current = ++sequence;
  if (!serial.value) return;
  busy.value = true;
  error.value = "";
  result.value = undefined;
  try {
    const response = await api.lookupSerial(props.company, serial.value);
    if (current === sequence) result.value = response;
  } catch (e) {
    if (current === sequence) error.value = e instanceof ApiError ? t("errors." + e.code) : t("loadFailed");
  } finally { if (current === sequence) busy.value = false; }
}
watch(() => props.scanned, value => {
  if (value) { serial.value = value; void lookup(); }
}, { immediate:true });
</script>
<template>
  <section class="panel space-y-2" data-test="warranty">
    <form v-if="!scanned" class="flex flex-wrap items-end gap-2" @submit.prevent="lookup">
      <label>{{ t("trackingSerialNumber") }}
        <input v-model.trim="serial" class="field" dir="ltr" maxlength="80" required :disabled="busy" @input="result=undefined">
      </label>
      <button class="action" :disabled="busy">{{ t("pcWarranty") }}</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="result" class="space-y-2 break-words">
      <strong><bdi>{{ result.sku }} · {{ result.serial }}</bdi></strong>
      <p v-if="!result.sales.length">{{ t("pcNoSale") }}</p>
      <article v-for="sale in result.sales" :key="sale.name" class="border-s-4 border-blue-500 ps-3">
        <bdi>{{ sale.name }} · {{ displayDate(sale.posting_date) }} · {{ sale.customer_name }} · {{ sale.delivery }}</bdi>
        <p>{{ t(sale.coverage === "active" ? "pcActive" : sale.coverage === "expired" ? "pcExpired" : "pcUnknown") }}
          <template v-if="sale.expiry"> · {{ t("trackingWarranty") }} <bdi>{{ displayDate(sale.expiry) }}</bdi> · {{ sale.days }} {{ t("pcDays") }}</template>
        </p>
      </article>
      <template v-if="result.build">
        <bdi>{{ result.device }} · {{ result.build.work_order }} · {{ result.build.display_code }}</bdi>
        <p v-for="(part,i) in result.build.components" :key="i"><bdi>{{ part.sku }} × {{ part.quantity }} · {{ part.serial_numbers.join(", ") }}</bdi></p>
        <p v-for="(change,i) in result.build.changes" :key="'change'+i">{{ t(change.reason ? 'buildQuarantined':'buildReplacement') }} · <bdi>{{ change.serial }} {{ change.reason }}</bdi></p>
      </template>
      <p v-if="result.returns.length">{{ t("pcReturn") }} · <bdi>{{ result.returns.join(", ") }}</bdi></p>
      <p v-for="visit in result.repairs?.visits" :key="visit.repair_id">{{ t("navRepairs") }} · <bdi>{{ visit.received_date }} · {{ visit.display_code }} · {{ visit.status }}</bdi></p>
      <p v-for="part in result.installations?.checks" :key="part.part_serial">{{ t("buildReplacement") }} · <bdi>{{ part.part_serial }}</bdi></p>
    </div>
  </section>
</template>
