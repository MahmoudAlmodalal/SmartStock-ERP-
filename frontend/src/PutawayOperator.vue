<script setup lang="ts">
import { computed, ref } from "vue";
import { ApiError, call } from "./api";
import { locale } from "./i18n";

const props = defineProps<{ companyId: string; actor: string; warehouseId: string; locationId: string; code: string }>();
const emit = defineEmits<{ moved: [voucher: string]; "session-changed": [failure: ApiError] }>();
const messages = {
  en: { title: "Put away stock", receipt: "Purchase receipt", find: "Look up", remaining: "Remaining", qty: "Units",
    serials: "Serial numbers, one per line", lot: "Batch number",
    confirm: "Confirm transfer to", failed: "Check the receipt, stock and access, then try again.",
    pending: "Transfer unconfirmed. Check the original before retrying.", check: "Check transfer",
    retry: "Retry same transfer", saved: "Transfer confirmed", blocked: "This browser cannot safely save the pending operation." },
  de: { title: "Ware einlagern", receipt: "Wareneingangsbeleg", find: "Suchen", remaining: "Verbleibend", qty: "Stück",
    serials: "Eine Seriennummer pro Zeile", lot: "Chargennummer",
    confirm: "Umlagerung bestätigen nach", failed: "Beleg, Bestand und Berechtigung prüfen und erneut versuchen.",
    pending: "Umlagerung unbestätigt. Zuerst den ursprünglichen Vorgang prüfen.", check: "Umlagerung prüfen",
    retry: "Dieselbe Umlagerung wiederholen", saved: "Umlagerung bestätigt", blocked: "Der Browser kann den Vorgang nicht sicher speichern." },
  ar: { title: "تسكين البضاعة", receipt: "سند استلام المشتريات", find: "بحث", remaining: "المتبقي", qty: "الكمية",
    serials: "رقم تسلسلي واحد في كل سطر", lot: "رقم الدفعة",
    confirm: "تأكيد النقل إلى", failed: "تحقق من السند والمخزون والصلاحيات ثم أعد المحاولة.",
    pending: "لم يتم تأكيد النقل بعد. تحقق من العملية الأصلية قبل تكرارها.", check: "تحقق من النقل",
    retry: "أعد نفس عملية النقل", saved: "تم تأكيد النقل", blocked: "تعذر حفظ العملية بأمان في هذا المتصفح." },
};
const text = computed(() => messages[locale.value]);
type Line = { product_id: string; receipt_detail: string; sku: string; accepted: number; serials: boolean; batch: boolean };
type Preview = Line & { remaining: number; receipt: string; location_id: string };
type Command = { company_id: string; warehouse_id: string; location_id: string; receipt: string;
  receipt_detail: string; product_id: string; quantity: number; operation_ref: string; serial_numbers?: string[]; batch_number?: string };
type Result = Command & { stock_entry: string };
const target = { company_id: props.companyId, warehouse_id: props.warehouseId, location_id: props.locationId };
const key = JSON.stringify(["ss-putaway", props.actor, target]);
const busy = ref(false), failed = ref(false), blocked = ref(false), retry = ref(false);
const receipt = ref(""), voucher = ref(""), quantity = ref(1);
const serials = ref(""), lot = ref("");
const lines = ref<Line[]>([]);
const preview = ref<Preview>();
const pending = ref<Command>();
try {
  const raw = sessionStorage.getItem(key);
  if (raw) {
    const command = JSON.parse(raw);
    if (!matches(command, target) || !command.operation_ref || !command.receipt_detail || !command.receipt ||
        !command.product_id || !Number.isSafeInteger(command.quantity) || command.quantity < 1) throw Error();
    pending.value = command;
  }
} catch { blocked.value = true; }
function matches(received: Record<string, unknown>, expected: Record<string, unknown>) {
  return Object.entries(expected).every(([key, value]) => Array.isArray(value)
    ? JSON.stringify(received[key]) === JSON.stringify(value) : received[key] === value);
}
function reset() {
  lines.value = [];
  preview.value = undefined;
  serials.value = lot.value = "";
  failed.value = false;
  voucher.value = "";
}
async function run(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  failed.value = false;
  try { await action(); }
  catch (e) {
    failed.value = true;
    if (e instanceof ApiError && e.code === "authentication_required") emit("session-changed", e);
  } finally { busy.value = false; }
}
function find() {
  if (!receipt.value.trim() || pending.value) return;
  reset();
  void run(async () => {
    const { data } = await call<{receipt: string; lines: Line[]}>("GET", "putaway_sources",
      { company_id: props.companyId, warehouse_id: props.warehouseId, receipt: receipt.value }, "no-store");
    if (data.receipt !== receipt.value || !Array.isArray(data.lines) || !data.lines.length) throw Error();
    lines.value = data.lines;
  });
}
function review(line: Line) {
  preview.value = undefined;
  serials.value = lot.value = "";
  void run(async () => {
    const { data } = await call<Preview>("GET", "preview_putaway",
      { ...target, receipt: receipt.value, product_id: line.product_id, receipt_detail: line.receipt_detail }, "no-store");
    if (!matches(data, { ...line, receipt: receipt.value, location_id: props.locationId }) ||
        !Number.isSafeInteger(data.remaining) || data.remaining < 0 || data.remaining > line.accepted) throw Error();
    quantity.value = 1;
    preview.value = data;
  });
}
function submit() {
  const line = preview.value;
  if (!line || !Number.isSafeInteger(quantity.value) || quantity.value < 1 || quantity.value > line.remaining ||
      busy.value || pending.value || blocked.value) return;
  try {
    const command = { ...target, receipt: line.receipt, receipt_detail: line.receipt_detail,
      ...(line.serials ? { serial_numbers: serials.value.split(/\s+/).filter(Boolean).sort() } : {}),
      ...(line.batch ? { batch_number: lot.value.trim() } : {}),
      product_id: line.product_id, operation_ref: crypto.randomUUID(), quantity: quantity.value };
    sessionStorage.setItem(key, JSON.stringify(command));
    pending.value = command;
  } catch { blocked.value = true; return; }
  attempt(false);
}
function attempt(check: boolean) {
  const command = pending.value;
  if (!command) return;
  void run(async () => {
    retry.value = false;
    let result: Result;
    try {
      result = check ? (await call<Result>("GET", "putaway_result", { company_id: props.companyId,
        warehouse_id: props.warehouseId, operation_ref: command.operation_ref }, "no-store")).data
        : (await call<Result>("POST", "confirm_putaway", command)).data;
    } catch (e) {
      if (e instanceof ApiError && check && e.status === 404) { retry.value = true; return; }
      if (!check && e instanceof ApiError && !e.uncertain && [400, 409].includes(e.status) && e.code !== "idempotency_conflict") {
        sessionStorage.removeItem(key);
        pending.value = undefined;
        reset();
      }
      throw e;
    }
    if (!matches(result, command) || typeof result.stock_entry !== "string" || !result.stock_entry.trim()) throw Error();
    sessionStorage.removeItem(key);
    pending.value = undefined;
    reset();
    voucher.value = result.stock_entry;
    emit("moved", result.stock_entry);
  });
}
</script>

<template>
  <details class="p-3 text-sm" :open="!!pending || !!voucher">
    <summary class="cursor-pointer font-semibold">{{ text.title }} · <bdi>{{ code }}</bdi></summary>
    <p v-if="blocked" role="alert">{{ text.blocked }}</p>
    <fieldset v-else class="mt-3 space-y-3" :disabled="busy">
      <div v-if="pending" class="space-y-2">
        <p role="status">{{ text.pending }} <bdi>{{ pending.receipt }} · {{ pending.quantity }} · {{ pending.operation_ref }}</bdi></p>
        <button class="action" type="button" @click="attempt(true)">{{ text.check }}</button>
        <button v-if="retry" class="action" type="button" @click="attempt(false)">{{ text.retry }}</button>
      </div>
      <template v-else>
        <form class="flex flex-wrap items-end gap-2" @submit.prevent="find">
          <label>{{ text.receipt }}<input v-model.trim="receipt" class="field" required maxlength="140" dir="ltr" @input="reset"/></label>
          <button class="action">{{ text.find }}</button>
        </form>
        <div v-if="lines.length" class="flex flex-wrap gap-2">
          <button v-for="line in lines" :key="line.receipt_detail" class="action" type="button" @click="review(line)">
            <bdi>{{ line.sku }} · {{ line.receipt_detail }}</bdi>
          </button>
        </div>
        <form v-if="preview" class="flex flex-wrap items-end gap-3" @submit.prevent="submit">
          <p><bdi>{{ preview.sku }}</bdi> · {{ text.remaining }} {{ preview.remaining }}</p>
          <template v-if="preview.remaining">
            <label>{{ text.qty }}<input v-model.number="quantity" class="field" type="number" required min="1" :max="preview.remaining" step="1"/></label>
            <label v-if="preview.batch">{{ text.lot }}<input v-model="lot" dir="ltr" class="field" required maxlength="80"/></label>
            <label v-if="preview.serials">{{ text.serials }}<textarea v-model="serials" dir="ltr" class="field" required rows="3"/></label>
            <button class="action">{{ text.confirm }} <bdi>{{ code }}</bdi></button>
          </template>
        </form>
      </template>
      <p v-if="failed" role="alert">{{ text.failed }}</p>
      <p v-if="voucher" role="status">{{ text.saved }} · <bdi>{{ voucher }}</bdi></p>
    </fieldset>
  </details>
</template>
