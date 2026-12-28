<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { ApiError } from "./api";
import { localizeAmount, t } from "./i18n";
import { newOperationRef } from "./pending";
import type { Resolution, Variance } from "./pos";
import { amount, pending, pos, type Action, type Basket, type PosShift, type Register, type Submission } from "./pos";

const props = defineProps<{ companyId: string; login: string; offline?: boolean }>();
const emit = defineEmits<{ sessionChanged: [error: unknown] }>();
const registers = ref<Register[]>([]);
const registerId = ref("");
const current = computed(() => registers.value.find(item => item.register_id === registerId.value));
const scope = computed(() => ({ company_id: props.companyId, register_id: registerId.value }));
const shift = ref<PosShift>();
const slip = ref<PosShift["checkouts"][number]>();
async function printSummary(row: PosShift["checkouts"][number]) {
  slip.value = row;
  await nextTick();
  try {
    if (slip.value && document.querySelector(".pos-payment-slip")) window.print();
  } finally {
    slip.value = undefined;
  }
}
const opening = ref("");
const counted = ref("");
const terminalTotal = ref("");
const needsTerminalTotal = computed(() => terminalTotal.value !== "" ||
  (!!shift.value && amount(shift.value.card_sales) !== "0.00"));
const movement = ref("");
const kind = ref<"paid_in" | "paid_out">("paid_in");
const reason = ref("");
const order = ref("");
const basket = ref<Basket>();
const cash = ref("");
const card = ref("");
const terminal = ref("");
const confirmed = ref(false);
const saved = ref<Submission | null>(null);
const canReplay = ref(false);
const slot = computed(() => "smartstock:pos:" + JSON.stringify([props.companyId, props.login, registerId.value]));
const reviewSlot = computed(() => slot.value + ":review");
const variances = ref<Variance[]>();
const notes = ref<Record<string, string>>({});
const pendingReview = ref<Resolution>();
const reviewed = ref("");
async function readReviews() {
  variances.value = undefined;
  const result = await pos.variances(scope.value);
  if (result.company_id !== props.companyId || result.register_id !== registerId.value ||
      result.currency !== current.value?.currency || !Array.isArray(result.pending)) throw new Error();
  variances.value = result.pending;
}
function loadReviews() {
  reviewed.value = "";
  return run(readReviews);
}
function resolveReview(ref?: string) {
  return run(async () => {
    if (!current.value?.can_review) return;
    if (ref && !pendingReview.value) {
      const note = notes.value[ref]?.trim();
      if (!note) return;
      const request = { ...scope.value, operation_ref: newOperationRef(), close_ref: ref, resolution: note };
      sessionStorage.setItem(reviewSlot.value, JSON.stringify(request));
      pendingReview.value = request;
    }
    const body = pendingReview.value;
    if (!body || body.company_id !== props.companyId || body.register_id !== registerId.value) throw new Error();
    try {
      const result = await pos.resolve(body);
      if (result.operation_ref !== body.operation_ref || result.close_ref !== body.close_ref ||
          result.reviewer !== props.login || result.resolution !== body.resolution) throw new Error();
      reviewed.value = body.close_ref;
      variances.value = variances.value?.filter(row => row.close_ref !== body.close_ref);
      delete notes.value[body.close_ref];
    } catch (e) {
      if (e instanceof ApiError && !e.uncertain && [400, 403, 409].includes(e.status)) {
        sessionStorage.removeItem(reviewSlot.value);
        pendingReview.value = undefined;
        variances.value = undefined;
      }
      throw e;
    }
    sessionStorage.removeItem(reviewSlot.value);
    pendingReview.value = undefined;
    if (!variances.value?.length) await readReviews();
  });
}
const terminalValid = computed(() => /^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$/.test(terminal.value) &&
  !/\d{12}/.test(terminal.value.replace(/[._/-]/g, "")));
const splitMatches = computed(() => {
  const cents = (s: string) => BigInt(s.replace(".", ""));
  const a = amount(cash.value), b = amount(card.value), due = amount(basket.value?.outstanding_amount ?? "");
  return !!a && !!b && !!due && due !== "0.00" && cents(a) + cents(b) === cents(due);
});
const hasCard = computed(() => !!amount(card.value) && amount(card.value) !== "0.00");
const canCharge = computed(() => splitMatches.value && (!hasCard.value || (terminalValid.value && confirmed.value)));
watch([cash, card, terminal], () => { confirmed.value = false; }, { flush: "sync" });
watch(order, () => { basket.value = undefined; }, { flush: "sync" });
function resetForms() {
  opening.value = counted.value = terminalTotal.value = movement.value = reason.value = "";
  order.value = cash.value = card.value = terminal.value = "";
  basket.value = undefined;
  kind.value = "paid_in";
}
const busy = ref(false);
const error = ref("");
const money = (value: string) => localizeAmount(value) + " " + current.value?.currency;
function release(ref: string) {
  if (pending(slot.value, scope.value)?.operation_ref === ref) localStorage.removeItem(slot.value);
  saved.value = pending(slot.value, scope.value);
}

async function run(task: () => Promise<void>) {
  if (busy.value || props.offline) return;
  busy.value = true;
  error.value = "";
  try {
    await task();
  } catch (e) {
    error.value = e instanceof ApiError ? "errors." + e.code : "loadFailed";
    emit("sessionChanged", e);
  } finally {
    busy.value = false;
  }
}
function refresh() {
  return run(async () => {
    canReplay.value = false;
    saved.value = null;
    shift.value = undefined;
    variances.value = undefined;
    notes.value = {};
    reviewed.value = "";
    pendingReview.value = undefined;
    resetForms();
    if (!registers.value.length) {
      registers.value = await pos.registers(props.companyId);
      registerId.value = registers.value[0]?.register_id ?? "";
    }
    if (!current.value) return;
    if (current.value.can_review) {
      const value = sessionStorage.getItem(reviewSlot.value);
      if (value) pendingReview.value = JSON.parse(value);
    }
    saved.value = pending(slot.value, scope.value);
    if (saved.value) {
      const ref = saved.value.operation_ref;
      try {
        await pos.result(scope.value, ref);
        release(ref);
      } catch (e) {
        if (!(e instanceof ApiError) || e.code !== "pos_result_not_found") throw e;
        canReplay.value = true;
        return;
      }
    }
    shift.value = await pos.shift(scope.value);
  });
}
onMounted(refresh);
async function send(body: Submission) {
  canReplay.value = false;
  saved.value = body;
  try {
    shift.value = await pos.submit(body);
  } catch (e) {
    if (e instanceof ApiError && !e.uncertain && e.status >= 400 && e.status < 500 && e.status !== 408)
      release(body.operation_ref);
    throw e;
  }
  release(body.operation_ref);
  resetForms();
}
function submit(action: Action) {
  if (saved.value) return;
  return run(async () => {
    saved.value = pending(slot.value, scope.value);
    if (saved.value) return;
    const body = { ...scope.value, ...action, operation_ref: newOperationRef() };
    localStorage.setItem(slot.value, JSON.stringify(body));
    await send(body);
  });
}
function replay() {
  if (!canReplay.value || !saved.value) return;
  const body = saved.value;
  run(async () => {
    if (pending(slot.value, scope.value)?.operation_ref !== body.operation_ref) throw new Error();
    await send(body);
  });
}
function findOrder() {
  if (!order.value || saved.value) return;
  run(async () => {
    basket.value = undefined;
    const result = await pos.basket(scope.value, order.value);
    if (!result.order_id || result.currency !== current.value?.currency || !amount(result.outstanding_amount))
      throw new ApiError("pos_basket_unavailable", 409, "Invalid order");
    basket.value = result;
    cash.value = result.outstanding_amount;
    card.value = "0.00";
    terminal.value = "";
    confirmed.value = false;
  });
}
function checkout() {
  if (!canCharge.value || !basket.value || !shift.value?.shift_id) return;
  submit({ method: "complete_checkout", shift_id: shift.value.shift_id, order_id: basket.value.order_id,
    cash: amount(cash.value)!, card: amount(card.value)!,
    ...(hasCard.value && { terminal_reference: terminal.value, terminal_confirmed: true }) });
}
function openShift() {
  const value = amount(opening.value);
  if (value && shift.value && shift.value.status !== "open")
    submit({ method: "open_pos_shift", opening_float: value });
}
function record() {
  const value = amount(movement.value);
  if (value && value !== "0.00" && reason.value && shift.value?.shift_id)
    submit({ method: "record_pos_movement", shift_id: shift.value.shift_id, kind: kind.value, amount: value, reason: reason.value });
}
function closeShift() {
  const value = amount(counted.value);
  const cardTotal = amount(terminalTotal.value);
  if (needsTerminalTotal.value && !cardTotal) return;
  if (value && shift.value?.shift_id)
    submit({ method: "close_pos_shift", shift_id: shift.value.shift_id, counted_cash: value,
      ...(cardTotal && { counted_card: cardTotal }) });
}
</script>

<template>
  <section class="space-y-4" data-test="pos" :aria-busy="busy">
    <div class="panel flex flex-wrap items-end gap-3">
      <label class="grow">{{ t("pos.register") }}
        <select class="field" v-model="registerId" :disabled="busy || offline" @change="refresh">
          <option v-for="item in registers" :key="item.register_id" :value="item.register_id">
            {{ item.branch }} · {{ item.register_id }} · {{ item.currency }}
          </option>
        </select>
      </label>
      <button class="action" data-test="pos-refresh" :disabled="busy || offline" @click="refresh">{{ t("pos.refresh") }}</button>
    </div>
    <p v-if="busy" role="status">{{ t("loading") }}</p>
    <p v-if="error" class="panel" role="alert">{{ t(error) }}</p>
    <section v-if="current?.can_review" class="panel space-y-3">
      <button type="button" class="action" data-test="pos-variances" :disabled="busy || offline" @click="loadReviews">
        {{ t("pos.variances") }}
      </button>
      <p v-if="reviewed" role="status" data-test="pos-resolution-done">{{ t("pos.reviewed") }} · <bdi>{{ reviewed }}</bdi></p>
      <div v-if="pendingReview">
        <p><bdi>{{ pendingReview.close_ref }}</bdi> · <bdi>{{ pendingReview.resolution }}</bdi></p>
        <button type="button" class="action" data-test="pos-retry-review" :disabled="busy || offline" @click="resolveReview()">
          {{ t("pos.replay") }}
        </button>
      </div>
      <p v-if="variances?.length === 0" role="status">{{ t("pos.noVariances") }}</p>
      <form v-for="row in variances" :key="row.close_ref" class="space-y-2" @submit.prevent="resolveReview(row.close_ref)">
        <p class="break-all"><bdi>{{ row.cashier }}</bdi> · <bdi>{{ row.shift_id }}</bdi></p>
        <p>{{ t("pos.counted") }} <bdi>{{ money(row.counted_cash) }}</bdi> · {{ t("pos.difference") }} <bdi>{{ money(row.difference) }}</bdi></p>
        <p v-if="row.counted_card && row.card_difference">{{ t("pos.terminalTotal") }} <bdi>{{ money(row.counted_card) }}</bdi>
          · {{ t("pos.difference") }} <bdi>{{ money(row.card_difference) }}</bdi></p>
        <label class="block">{{ t("pos.resolution") }}
          <input class="field" v-model.trim="notes[row.close_ref]" data-test="pos-resolution" maxlength="300" required
            :disabled="busy || offline || !!pendingReview" />
        </label>
        <button class="action" data-test="pos-resolve"
          :disabled="busy || offline || !!pendingReview || !notes[row.close_ref]">{{ t("pos.resolve") }}</button>
      </form>
    </section>
    <div v-if="saved" class="panel space-y-2" role="alert">
      <p>{{ t("pos.pending") }} <bdi>{{ saved.operation_ref }}</bdi></p>
      <template v-if="canReplay">
        <p v-if="saved.method === 'complete_checkout'">
          <bdi>{{ saved.order_id }}</bdi> · {{ t("payCash") }} {{ money(saved.cash) }}
          · {{ t("payCardTerminal") }} {{ money(saved.card) }} <bdi>{{ saved.terminal_reference }}</bdi>
        </p>
        <p v-else-if="saved.method === 'record_pos_movement'">{{ t("pos." + saved.kind) }} {{ money(saved.amount) }} · {{ saved.reason }}</p>
        <p v-else-if="saved.method === 'open_pos_shift'">{{ t("pos.opening") }} {{ money(saved.opening_float) }}</p>
        <p v-else>{{ t("pos.counted") }} {{ money(saved.counted_cash) }}</p>
        <button class="action" data-test="pos-replay" :disabled="busy || offline" @click="replay">{{ t("pos.replay") }}</button>
      </template>
    </div>
    <fieldset v-if="shift && current" :disabled="busy || offline || !!saved" class="min-w-0 space-y-4">
      <form v-if="shift.status !== 'open'" @submit.prevent="openShift" class="panel flex flex-wrap items-end gap-3">
        <label>{{ t("pos.opening") }} · {{ current.currency }}
          <input class="field" dir="ltr" inputmode="decimal" required data-test="pos-float" v-model="opening" />
        </label>
        <button type="submit" :disabled="!amount(opening)" data-test="pos-open" class="action primary">{{ t("pos.open") }}</button>
      </form>
      <div v-if="shift.status !== 'idle'" class="panel">
        <h2>{{ t(shift.status === "open" ? "pos.openStatus" : "pos.closed") }} · <bdi>{{ shift.shift_id }}</bdi></h2>
        <dl class="grid gap-4 mt-3 sm:grid-cols-3">
          <div v-for="field in (['opening_float','cash_sales','card_sales','paid_in','paid_out','expected_cash'] as const)" :key="field">
            <dt class="subtle">{{ t("pos." + field) }}</dt>
            <dd class="font-semibold num"><bdi dir="ltr">{{ money(shift[field]) }}</bdi></dd>
          </div>
        </dl>
        <p v-if="shift.status === 'closed'" class="mt-3">
          {{ t("pos.counted") }} <bdi dir="ltr">{{ money(shift.counted_cash!) }}</bdi>
          · {{ t("pos.difference") }} <bdi dir="ltr">{{ money(shift.difference!) }}</bdi>
        </p>
        <p v-if="shift.counted_card && shift.card_difference">
          {{ t("pos.terminalTotal") }} <bdi dir="ltr">{{ money(shift.counted_card) }}</bdi>
          · {{ t("pos.difference") }} <bdi dir="ltr">{{ money(shift.card_difference) }}</bdi>
        </p>
        <p v-if="shift.review_required" data-test="pos-review" role="alert">{{ t("pos.review") }}</p>
        <p v-else-if="shift.reviewed" role="status">{{ t("pos.reviewed") }}</p>
      </div>
      <div v-if="shift.status === 'open'" class="panel space-y-4">
        <form class="flex flex-wrap items-end gap-3" @submit.prevent="findOrder">
          <label class="grow">{{ t("pos.order") }}
            <input class="field" dir="ltr" required v-model.trim="order" data-test="pos-order" autocomplete="off" />
          </label>
          <button class="action" data-test="pos-find" :disabled="!order">{{ t("pos.find") }}</button>
        </form>
        <form v-if="basket" class="space-y-3" @submit.prevent="checkout">
          <h2><bdi>{{ basket.external_order_id }}</bdi> · <bdi dir="ltr">{{ money(basket.outstanding_amount) }}</bdi></h2>
          <ul><li v-for="(line, index) in basket.lines" :key="index"><bdi>{{ line.sku }}</bdi> × {{ line.quantity }}</li></ul>
          <div class="grid gap-3 sm:grid-cols-2">
            <label>{{ t("payCash") }}
              <input class="field" dir="ltr" inputmode="decimal" data-test="pos-cash" v-model="cash" required />
            </label>
            <label>{{ t("payCardTerminal") }}
              <input class="field" dir="ltr" inputmode="decimal" data-test="pos-card" v-model="card" required />
            </label>
          </div>
          <p v-if="!splitMatches" role="alert">{{ t("pos.split") }}</p>
          <template v-if="hasCard">
            <label class="block">{{ t("payTerminalRef") }}
              <input class="field" dir="ltr" data-test="pos-terminal" v-model.trim="terminal" required maxlength="64"
                autocomplete="off" spellcheck="false" aria-describedby="pos-terminal-help" />
            </label>
            <p class="subtle" id="pos-terminal-help">{{ t("payTerminalHint") }}</p>
            <label class="flex items-start gap-2">
              <input type="checkbox" data-test="pos-confirm" v-model="confirmed" :disabled="!terminalValid || !splitMatches" required />
              <span>{{ t("payTerminalConfirm") }} <bdi dir="ltr">{{ money(amount(card)!) }}</bdi></span>
            </label>
          </template>
          <button class="action primary" data-test="pos-pay" :disabled="!canCharge">{{ t("pos.pay") }}</button>
        </form>
      </div>
      <div v-if="shift.status === 'open'" class="grid gap-4 lg:grid-cols-2">
        <form class="panel space-y-3" @submit.prevent="record">
          <label class="block">{{ t("pos.movement") }}
            <select v-model="kind" class="field">
              <option value="paid_in">{{ t("pos.paid_in") }}</option>
              <option value="paid_out">{{ t("pos.paid_out") }}</option>
            </select>
          </label>
          <label class="block">{{ t("payAmount") }} · {{ current.currency }}
            <input class="field" dir="ltr" inputmode="decimal" data-test="pos-movement" v-model="movement" required />
          </label>
          <label class="block">{{ t("pos.reason") }}
            <input class="field" data-test="pos-reason" maxlength="120" v-model.trim="reason" required />
          </label>
          <button class="action" data-test="pos-record"
            :disabled="!amount(movement) || amount(movement) === '0.00' || !reason">{{ t("pos.record") }}</button>
        </form>
        <form class="panel space-y-3" @submit.prevent="closeShift">
          <label class="block">{{ t("pos.counted") }} · {{ current.currency }}
            <input class="field" dir="ltr" inputmode="decimal" required data-test="pos-count" v-model="counted" />
          </label>
          <p v-if="amount(counted) && amount(counted) !== shift.expected_cash" role="alert">{{ t("pos.review") }}</p>
          <label class="block">{{ t("pos.terminalTotal") }} · {{ current.currency }}
            <input class="field" dir="ltr" inputmode="decimal" :required="needsTerminalTotal"
              data-test="pos-terminal-total" v-model="terminalTotal" />
          </label>
          <p v-if="amount(terminalTotal) && amount(terminalTotal) !== shift.card_sales" role="alert">{{ t("pos.review") }}</p>
          <button class="action" data-test="pos-close" :disabled="!amount(counted) || (needsTerminalTotal && !amount(terminalTotal))">{{ t("pos.close") }}</button>
        </form>
      </div>
      <section v-if="shift.checkouts.length" class="panel">
        <h2>{{ t("pos.history") }}</h2>
        <div v-for="row in shift.checkouts" :key="row.operation_ref" class="border-b py-3">
          <bdi>{{ row.external_order_id }}</bdi> · {{ t("payCash") }} <bdi dir="ltr">{{ money(row.cash) }}</bdi>
          · {{ t("payCardTerminal") }} <bdi dir="ltr">{{ money(row.card) }}</bdi>
          <p class="subtle"><bdi>{{ row.payment_entries.join(" · ") }}</bdi></p>
          <button class="action mt-2" type="button" data-test="pos-print" @click="printSummary(row)">{{ t("printRows") }}</button>
        </div>
      </section>
      <Teleport to="body">
        <article v-if="slip" class="pos-payment-slip">
          <h2>{{ t("pos.summary") }}</h2>
          <p><bdi>{{ current.branch }}</bdi> · <bdi>{{ current.register_id }}</bdi></p>
          <p><bdi>{{ slip.external_order_id }}</bdi></p>
          <p v-for="(line, index) in slip.lines" :key="index"><bdi>{{ line.sku }}</bdi> × {{ line.quantity }}</p>
          <p>{{ t("payCash") }} <bdi dir="ltr">{{ money(slip.cash) }}</bdi></p>
          <p>{{ t("payCardTerminal") }} <bdi dir="ltr">{{ money(slip.card) }}</bdi></p>
          <p><bdi>{{ slip.payment_entries.join(" · ") }}</bdi></p>
          <p><bdi>{{ slip.operation_ref }}</bdi></p>
        </article>
      </Teleport>
    </fieldset>
  </section>
</template>

<style>
.pos-payment-slip { display: none; }
@media print {
  body:has(.pos-payment-slip) > :not(.pos-payment-slip) { display: none !important; }
  .pos-payment-slip { display: block; width: min(70mm,100%); font: 10pt monospace; color: black; overflow-wrap: anywhere; }
  .pos-payment-slip h2 { font-weight: bold; margin-block-end: 3mm; }
}
</style>
