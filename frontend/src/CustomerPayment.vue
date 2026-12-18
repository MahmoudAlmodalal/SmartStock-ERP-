<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, ApiError, type CustomerPayment, type Order } from "./api";
import PaymentSummary from "./PaymentSummary.vue";
import { localizeAmount, t } from "./i18n";
import { normalizeDecimalInput } from "./decimal-input";

const props = defineProps<{ order: Order; companyId: string; label: string }>();
const emit = defineEmits<{ cancel: []; saved: [] }>();
const dialog = ref<HTMLDialogElement>();
const amount = ref("");
const method = ref<CustomerPayment["payment_method"]>("cash");
const number = ref("");
const day = ref("");
const confirmed = ref(false);
const terminal = computed(() => method.value === "card_terminal");
const limit = computed(() => terminal.value ? props.order.terminal_due : props.order.outstanding_amount);
const value = computed(() => normalizeDecimalInput(amount.value) ?? amount.value);
const terminalRefValid = computed(() =>
  /^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$/.test(number.value.trim())
  && !/\d{12}/.test(number.value.replace(/[._/-]/g, "")));
watch([method, amount, number], () => { confirmed.value = false; }, { flush: "sync" });
const busy = ref(false);
const retry = ref<CustomerPayment>();
const error = ref("");
const field = "block w-full mt-1 rounded border border-slate-500 bg-transparent px-3 py-2";
function cents(raw?: string | null) {
  if (!raw || !/^\d{1,14}(\.\d{1,2})?$/.test(raw)) return null;
  const [whole, fraction = ""] = raw.split(".");
  return BigInt(whole + fraction.padEnd(2, "0"));
}
const left = computed(() => {
  const payment = cents(value.value);
  const outstanding = cents(props.order.outstanding_amount);
  const maximum = cents(limit.value);
  if (!payment || !outstanding || !maximum || payment > maximum || payment > outstanding) return null;
  const remaining = (outstanding - payment).toString().padStart(3, "0");
  return remaining.slice(0, -2) + "." + remaining.slice(-2);
});
const valid = computed(() => left.value !== null && (terminal.value
  ? terminalRefValid.value && confirmed.value
  : method.value === "cash" ||
  (number.value.trim() && (method.value !== "check" || day.value))));
onMounted(() => dialog.value?.showModal());

async function submit() {
  if (!valid.value || busy.value) return;
  const body = retry.value ?? {
    company_id: props.companyId, order_id: props.order.order_id, operation_reference: crypto.randomUUID(),
    amount: value.value, payment_method: method.value,
    ...(method.value !== "cash" && { reference_number: number.value.trim() }),
    ...(method.value === "check" && { reference_date: day.value }),
    ...(terminal.value && { terminal_confirmed: true }),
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
      <fieldset class="min-w-0 space-y-3" :disabled="busy || !!retry">
        <label class="block">{{ t("payAmount") }} · {{ order.currency }}
          <input v-model.trim="amount" dir="ltr" inputmode="decimal" autofocus required :class="field" data-test="payment-amount" :aria-invalid="!!amount && left === null" />
        </label>
        <button type="button" class="font-medium underline" data-test="payment-full" @click="amount = limit ?? ''">{{ t("payFull") }} <bdi v-if="terminal" dir="ltr">{{ localizeAmount(limit ?? "") }} {{ order.currency }}</bdi></button>
        <label class="block">{{ t("payMethod") }}
          <select v-model="method" :class="field" @change="number = ''; day = ''">
            <option value="cash">{{ t("payCash") }}</option>
            <option v-if="order.terminal_due" value="card_terminal">{{ t("payCardTerminal") }}</option>
            <option value="bank_transfer">{{ t("payBank") }}</option>
            <option value="check">{{ t("payCheck") }}</option>
          </select>
        </label>
        <template v-if="terminal">
          <label class="block">{{ t("payTerminalRef") }}
            <input v-model="number" dir="ltr" autocomplete="off" autocapitalize="off" spellcheck="false"
              data-test="terminal-reference" aria-describedby="terminal-hint" :aria-invalid="!!number && !terminalRefValid"
              maxlength="64" required :class="field" />
          </label>
          <p id="terminal-hint" class="text-sm">{{ t("payTerminalHint") }}</p>
          <label class="flex items-start gap-2">
            <input v-model="confirmed" type="checkbox" data-test="terminal-confirmed"
              :disabled="!terminalRefValid || left === null" required class="mt-1" />
            <span>{{ t("payTerminalConfirm") }} <bdi v-if="left !== null" dir="ltr">{{ localizeAmount(value) }} {{ order.currency }}</bdi></span>
          </label>
        </template>
        <label v-else-if="method !== 'cash'" class="block">{{ t(method === "check" ? "payNumber" : "payReference") }}
          <input v-model="number" maxlength="100" required :class="field" />
        </label>
        <label v-if="method === 'check'" class="block">{{ t("payDate") }}
          <input v-model="day" type="date" required :class="field" />
        </label>
      </fieldset>
      <p v-if="left !== null" aria-live="polite">{{ t("payAfter") }} <bdi dir="ltr">{{ localizeAmount(left) }} {{ order.currency }}</bdi></p>
      <p v-else-if="amount" role="alert">{{ t("payInvalid") }}</p>
      <p v-if="error" role="alert">{{ t(error) }}</p>
      <div class="flex flex-wrap justify-end gap-3">
        <button type="button" :disabled="busy" @click="emit('cancel')">{{ t("cancel") }}</button>
        <button type="submit" class="rounded bg-blue-700 px-4 py-2 text-white disabled:opacity-50" :disabled="busy || !valid">{{ t("payAction") }}</button>
      </div>
    </form>
  </dialog>
</template>
