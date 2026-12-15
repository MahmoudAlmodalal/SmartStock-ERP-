<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api, ApiError, type CustomerPayment, type Order } from "./api";
import PaymentSummary from "./PaymentSummary.vue";
import { t } from "./i18n";

const props = defineProps<{ order: Order; companyId: string; label: string }>();
const emit = defineEmits<{ cancel: []; saved: [] }>();
const dialog = ref<HTMLDialogElement>();
const amount = ref("");
const method = ref<CustomerPayment["payment_method"]>("cash");
const number = ref("");
const day = ref("");
const busy = ref(false);
const retry = ref<CustomerPayment>();
const error = ref("");
const field = "block w-full mt-1 rounded border border-slate-500 bg-transparent px-3 py-2";
const left = computed(() => {
  const cents = Math.round(Number(amount.value) * 100);
  const remaining = Math.round(Number(props.order.outstanding_amount) * 100) - cents;
  return /^\d+(\.\d{1,2})?$/.test(amount.value) && cents > 0 && remaining >= 0
    ? (remaining / 100).toFixed(2) : null;
});
const valid = computed(() => left.value !== null && (method.value === "cash" ||
  (number.value.trim() && (method.value !== "check" || day.value))));
onMounted(() => dialog.value?.showModal());

async function submit() {
  if (!valid.value || busy.value) return;
  const body = retry.value ?? {
    company_id: props.companyId, order_id: props.order.order_id, operation_reference: crypto.randomUUID(),
    amount: amount.value, payment_method: method.value,
    ...(method.value !== "cash" && { reference_number: number.value.trim() }),
    ...(method.value === "check" && { reference_date: day.value }),
  };
  busy.value = true;
  error.value = "";
  try {
    await api.recordCustomerPayment(body);
    emit("saved");
  } catch (e) {
    if (!(e instanceof ApiError) || e.uncertain) {
      retry.value = body;
      error.value = "payRetry";
    } else {
      retry.value = undefined;
      error.value = "errors." + e.code;
    }
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="payment-title" class="m-auto w-[min(94vw,30rem)] rounded-xl bg-white p-6 text-slate-900 shadow-xl backdrop:bg-black/50 dark:bg-slate-900 dark:text-white"
    @cancel.prevent="!busy && emit('cancel')">
    <form class="space-y-4" data-test="payment-form" @submit.prevent="submit">
      <h2 id="payment-title" class="text-xl font-semibold">{{ t("payAction") }}</h2>
      <p><bdi>{{ label }}</bdi> · {{ order.recipient_name || order.seller_account }}</p>
      <PaymentSummary :balance="order" />
      <fieldset class="space-y-3" :disabled="busy || !!retry">
        <label class="block">{{ t("payAmount") }} · {{ order.currency }}
          <input v-model.trim="amount" dir="ltr" inputmode="decimal" autofocus required :class="field" data-test="payment-amount" />
        </label>
        <button type="button" class="font-medium underline" data-test="payment-full" @click="amount = order.outstanding_amount ?? ''">{{ t("payFull") }}</button>
        <label class="block">{{ t("payMethod") }}
          <select v-model="method" :class="field" @change="number = ''; day = ''">
            <option value="cash">{{ t("payCash") }}</option>
            <option value="bank_transfer">{{ t("payBank") }}</option>
            <option value="check">{{ t("payCheck") }}</option>
          </select>
        </label>
        <label v-if="method !== 'cash'" class="block">{{ t(method === "check" ? "payNumber" : "payReference") }}
          <input v-model="number" maxlength="100" required :class="field" />
        </label>
        <label v-if="method === 'check'" class="block">{{ t("payDate") }}
          <input v-model="day" type="date" required :class="field" />
        </label>
      </fieldset>
      <p v-if="left !== null" aria-live="polite">{{ t("payAfter") }} <bdi dir="ltr">{{ left }} {{ order.currency }}</bdi></p>
      <p v-else-if="amount" role="alert">{{ t("payInvalid") }}</p>
      <p v-if="error" role="alert">{{ t(error) }}</p>
      <div class="flex justify-end gap-3">
        <button type="button" :disabled="busy" @click="emit('cancel')">{{ t("cancel") }}</button>
        <button type="submit" class="rounded bg-blue-700 px-4 py-2 text-white disabled:opacity-50" :disabled="busy || !valid">{{ t("payAction") }}</button>
      </div>
    </form>
  </dialog>
</template>
