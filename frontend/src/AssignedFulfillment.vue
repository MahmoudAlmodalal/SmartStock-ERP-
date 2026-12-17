<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api, ApiError } from "./api";
import { orderLabel } from "./displayCode";
import { t } from "./i18n";
import SerialInput from "./SerialInput.vue";

const props = defineProps<{ companyId: string; caps: string[] }>();
type Job = Awaited<ReturnType<typeof api.assignedPickList>>;
const reference = ref("");
const job = ref<Job>();
const busy = ref(false);
const message = ref("");
const failure = ref("");
const confirming = ref(false);
let revision = 0;
const scans = ref<string[]>([]);
const serials = computed(() => scans.value.map(text => text.split(/[\r\n,]+/).map(s => s.trim()).filter(Boolean)));
const pick = computed(() => props.caps.includes("pick_orders") && ["confirmed", "picking"].includes(job.value?.status ?? ""));
const dispatch = computed(() => props.caps.includes("dispatch_orders") && job.value?.status === "picked");
const invalid = computed(() => pick.value && job.value?.lines.some((line, index) => {
  if (!line.requires_serials) return false;
  const values = serials.value[index];
  return values.length !== line.quantity || new Set(values.map(s => s.toLowerCase())).size !== values.length;
}));

function reset() {
  revision++;
  job.value = undefined;
  confirming.value = false;
  message.value = failure.value = "";
  scans.value = [];
}
watch(reference, reset);
watch([() => props.companyId, () => props.caps.includes("pick_orders"), () => props.caps.includes("dispatch_orders")], reset);

function report(error: unknown, write = false) {
  if (error instanceof ApiError && !error.uncertain) {
    failure.value = error.status === 404 ? "ordersSearchEmpty" : "errors." + error.code;
  } else {
    failure.value = write ? "errors.change_unconfirmed" : "ordersRefreshFailed";
  }
}

async function search() {
  if (busy.value || !reference.value.trim()) return;
  reset();
  const requested = revision;
  busy.value = true;
  try {
    const result = await api.assignedPickList(props.companyId, reference.value.trim());
    if (revision !== requested) return;
    scans.value = result.lines.map(() => "");
    job.value = result;
  } catch (error) {
    if (revision === requested) report(error);
  } finally {
    busy.value = false;
  }
}

async function post() {
  const current = job.value;
  if (busy.value || !current?.lines.length || !confirming.value || invalid.value || !(pick.value || dispatch.value)) return;
  const body = { company_id: props.companyId, order_id: current.order_id };
  const requested = revision;
  busy.value = true;
  try {
    if (pick.value) {
      const picked = current.lines.map(({ reservation_id, location_id, sku, quantity, requires_serials }, index) => ({
        reservation_id, location_id, sku, quantity, ...(requires_serials ? { serial_numbers: serials.value[index] } : {}),
      }));
      const result = await api.confirmPick({ ...body, picked });
      if (revision !== requested) return;
      reset();
      message.value = result.status === "picked" ? "statusPicked" : "statusPicking";
    } else {
      await api.dispatchOrder(body);
      if (revision !== requested) return;
      reset();
      message.value = "statusDispatched";
    }
  } catch (error) {
    if (revision !== requested) return;
    reset();
    report(error, true);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="min-w-0 space-y-4 rounded border border-slate-300 p-4 dark:border-slate-700" data-test="assigned-fulfillment">
    <h2 class="text-xl font-semibold">{{ t("orderPickList") }}</h2>
    <form class="flex flex-wrap items-end gap-3" @submit.prevent="search">
      <label class="min-w-0 flex-1 basis-64">{{ t("ordersSearchLabel") }}
        <input v-model="reference" class="field w-full" dir="auto" maxlength="140" required :disabled="busy" data-test="assigned-reference">
      </label>
      <button type="submit" class="action" :disabled="busy || !reference.trim()">{{ t("ordersSearch") }}</button>
    </form>
    <p v-if="failure" role="alert" class="text-red-700 dark:text-red-300">{{ t(failure) }}</p>
    <p v-if="busy || message" role="status">{{ t(busy ? "loading" : message) }}</p>
    <template v-if="job">
      <h3 class="break-words font-semibold"><bdi>{{ orderLabel(job) }}</bdi> · {{ t("portalOrderState." + job.status) }}</h3>
      <ul class="space-y-3">
        <li v-for="(line, index) in job.lines" :key="line.reservation_id ?? index"
            class="space-y-1 break-words rounded border border-slate-300 p-3 dark:border-slate-700">
          <strong><bdi>{{ line.sku }}</bdi> · <bdi>{{ line.name }}</bdi></strong>
          <p>{{ t("shelfCode") }} <bdi>{{ line.location_code }}</bdi> · {{ t("quantity") }} {{ line.quantity }}</p>
          <p v-if="line.serial_numbers?.length"><bdi>{{ line.serial_numbers.join(", ") }}</bdi></p>
          <fieldset v-if="pick && line.requires_serials" :disabled="busy || confirming">
            <SerialInput v-model="scans[index]" :quantity="line.quantity" />
          </fieldset>
        </li>
      </ul>
      <div v-if="job.lines.length && (pick || dispatch)" class="flex flex-wrap items-center gap-2">
        <button v-if="!confirming" type="button" class="action" data-test="assigned-action"
          :disabled="busy || invalid" @click="confirming = true">{{ t(pick ? "orderPick" : "orderDispatch") }}</button>
        <template v-else>
          <strong>{{ t(pick ? "orderConfirmCollected" : "orderDispatch") }} · <bdi>{{ orderLabel(job) }}</bdi></strong>
          <button type="button" class="action bg-blue-700 text-white" :disabled="busy" data-test="assigned-confirm" @click="post">{{ t("confirm") }}</button>
          <button type="button" class="action" :disabled="busy" @click="confirming = false">{{ t("cancel") }}</button>
        </template>
      </div>
    </template>
  </section>
</template>
