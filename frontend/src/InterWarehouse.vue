<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ApiError, call } from "./api";

type Side = {name: string; locations: {name: string; location_code: string}[]};
type Route = {source: Side; destination: Side};
type Transfer = {
  hold_reason?: string;
  name: string; sku: string; status: string; quantity: number; received_qty: number;
  revision: number; source_location: string; destination_location: string; actions: string[];
};
type Pending = {method: "request_transfer" | "advance_transfer"; body: Record<string, unknown>};
const props = defineProps<{ companyId: string; login: string; locale: "en" | "ar" | "de" }>();
const sides = ["source", "destination"] as const;
const words: Record<string, string[]> = {
  title: ["Warehouse transfer", "Lagerumbuchung", "تحويل بين المستودعات"],
  source: ["Source", "Quelle", "المصدر"], destination: ["Destination", "Ziel", "الوجهة"],
  qty: ["Quantity", "Menge", "الكمية"], request: ["Request", "Anfordern", "طلب تحويل"],
  requested: ["Requested", "Angefordert", "مطلوب"], reserved: ["Reserved", "Reserviert", "محجوز"],
  prepared: ["Prepared", "Vorbereitet", "جاهز"], in_transit: ["In transit", "Unterwegs", "قيد النقل"],
  received: ["Received", "Empfangen", "مستلم"], reserve: ["Approve and segregate", "Genehmigen und aussondern", "موافقة وعزل الكمية"],
  prepare: ["Confirm preparation", "Vorbereitung bestätigen", "تأكيد التجهيز"],
  dispatch: ["Dispatch", "Versenden", "إرسال"], receive: ["Confirm receipt", "Eingang bestätigen", "تأكيد الاستلام"],
  close: ["Release to shelf", "Ins Regal einlagern", "إتاحة على الرف"],
  damage: ["Report damage", "Schaden melden", "تسجيل تلف"],
  loss: ["Report loss", "Verlust melden", "تسجيل فقدان"],
  loss_hold: ["On hold for missing goods", "Gesperrt wegen Verlust", "موقوف بسبب فقدان بضاعة"],
  damage_hold: ["On hold for damage", "Gesperrt wegen Schaden", "موقوف بسبب تلف بضاعة"],
  clear: ["Confirm goods located and inspected", "Fund und Prüfung bestätigen", "تأكيد العثور على البضاعة وسلامتها"],
  cancel: ["Cancel", "Stornieren", "إلغاء"], return: ["Confirm return to source", "Rückgabe an Quelle bestätigen", "تأكيد العودة للمصدر"],
  reason: ["Reason", "Grund", "السبب"], reload: ["Refresh", "Aktualisieren", "تحديث"],
  retry: ["Recover last action", "Letzte Aktion prüfen", "استعادة آخر عملية"],
  issue: ["Review permissions, stock and transfer status.", "Berechtigungen, Bestand und Status prüfen.", "راجع الصلاحيات والرصيد وحالة التحويل."],
  ordinary: ["Untracked stock only", "Nur Artikel ohne Seriennummer oder Charge", "للمنتجات غير المتتبعة فقط"],
};
const t = (key: string) => words[key]?.[{en: 0, de: 1, ar: 2}[props.locale]] ?? key;
const requiresReason = (action?: string) => !!action && ["loss", "damage", "clear", "cancel", "return"].includes(action);
const route = ref<Route>();
const list = ref<Transfer[]>([]);
const selected = ref({source: "", destination: ""});
const sku = ref(""), qty = ref(1), busy = ref(false), failed = ref(false);
const counts = ref<Record<string, number>>({}), reasons = ref<Record<string, string>>({});
const pending = ref<Pending>();
const scope = computed(() => JSON.stringify(["transfer", props.companyId, props.login]));
let sequence = 0;
function label(side: keyof Route, name: string) {
  const wh = route.value?.[side];
  return wh?.name + " · " + (wh?.locations.find(o => o.name === name)?.location_code ?? name);
}
async function load() {
  const seq = ++sequence;
  busy.value = true;
  failed.value = false;
  try {
    const ctx = {company_id: props.companyId};
    const [options, transfers] = await Promise.all([
      call<Route>("GET", "list_transfer_options", ctx, "no-store"),
      call<{transfers: Transfer[]}>("GET", "list_transfers", ctx, "no-store"),
    ]);
    if (seq !== sequence) return;
    route.value = options.data;
    list.value = transfers.data.transfers;
    counts.value = {};
    reasons.value = {};
  } catch {
    if (seq === sequence) {
      route.value = undefined;
      list.value = [];
      failed.value = true;
    }
  } finally { if (seq === sequence) busy.value = false; }
}
watch(scope, () => {
  ++sequence;
  list.value = [];
  route.value = undefined;
  selected.value = {source:"", destination:""};
  sku.value = "";
  qty.value = 1;
  pending.value = undefined;
  busy.value = false;
  try {
    const raw = sessionStorage.getItem(scope.value);
    if (raw) {
      const saved = JSON.parse(raw) as Pending;
      if (!["request_transfer", "advance_transfer"].includes(saved.method) ||
          saved.body.company_id !== props.companyId || !saved.body.operation_ref) throw new Error();
      pending.value = saved;
    }
    void load();
  } catch { failed.value = true; }
}, {immediate:true});

async function execute(row?: Transfer, action?: string) {
  if (busy.value) return;
  const seq = ++sequence;
  busy.value = true;
  failed.value = false;
  try {
    const recovering = !!pending.value;
    if (!pending.value) {
      const body = row ? {
        transfer_id: row.name, revision: row.revision, action,
        quantity: action === "receive" ? counts.value[row.name] : undefined,
        reason: requiresReason(action) ? reasons.value[row.name] : undefined
      } : { sku: sku.value.trim(), quantity: qty.value, source_location: selected.value.source, destination_location: selected.value.destination };
      const command: Pending = {method: row ? "advance_transfer" : "request_transfer",
        body: {...body, company_id: props.companyId, operation_ref: crypto.randomUUID()}};
      sessionStorage.setItem(scope.value, JSON.stringify(command));
      pending.value = command;
    }
    const {method, body} = pending.value;
    const lookup = recovering ? (await call<{result?: {operation_ref: string}}>("GET", "transfer_result",
      {company_id: props.companyId, operation_ref: body.operation_ref}, "no-store")).data.result : undefined;
    if (seq !== sequence) return;
    const result = lookup ?? (await call<{operation_ref: string}>("POST", method, body)).data;
    if (seq !== sequence) return;
    if (result.operation_ref !== body.operation_ref) throw new Error();
    sessionStorage.removeItem(scope.value);
    pending.value = undefined;
    sku.value = "";
    await load();
  } catch (error) {
    if (seq !== sequence) return;
    busy.value = false;
    failed.value = true;
    if (error instanceof ApiError && !error.uncertain && [400, 409].includes(error.status)) {
      sessionStorage.removeItem(scope.value);
      pending.value = undefined;
    }
  }
}
</script>

<template>
  <section class="transfer-area" :aria-busy="busy">
    <h3>{{ t("title") }}</h3>
    <p>{{ t("ordinary") }}</p>
    <button type="button" :disabled="busy" @click="load">{{ t("reload") }}</button>
    <button v-if="pending" type="button" :disabled="busy" @click="execute()">{{ t("retry") }}</button>
    <p v-if="failed" role="alert">{{ t("issue") }}</p>
    <fieldset v-if="route" :disabled="busy || !!pending">
      <form @submit.prevent="execute()">
        <label v-for="side in sides" :key="side">{{ t(side) }}
          <select v-model="selected[side]" required>
            <option value="" disabled>—</option>
            <option v-for="location in route[side].locations" :key="location.name" :value="location.name">{{ label(side, location.name) }}</option>
          </select>
        </label>
        <label>SKU <input v-model="sku" dir="ltr" required maxlength="64"></label>
        <label>{{ t("qty") }} <input v-model.number="qty" type="number" min="1" required></label>
        <button type="submit">{{ t("request") }}</button>
      </form>
      <article v-for="row in list" :key="row.name">
        <strong><bdi>{{ row.sku }}</bdi> · {{ t(row.status) }} · {{ row.received_qty }}/{{ row.quantity }}</strong>
        <p v-if="row.hold_reason"><bdi>{{ row.hold_reason }}</bdi></p>
        <div><bdi>{{ label("source", row.source_location) }}</bdi> → <bdi>{{ label("destination", row.destination_location) }}</bdi></div>
        <small dir="ltr">{{ row.name }}</small>
        <form v-for="action in row.actions" :key="action" @submit.prevent="execute(row, action)">
          <label v-if="action === 'receive'">{{ t("qty") }}
            <input v-model.number="counts[row.name]" type="number" min="1" :max="row.quantity-row.received_qty" required>
          </label>
          <label v-if="requiresReason(action)">{{ t("reason") }}
            <input v-model.trim="reasons[row.name]" required maxlength="140">
          </label>
          <button type="submit">{{ t(action) }}</button>
        </form>
      </article>
    </fieldset>
  </section>
</template>

<style scoped>
.transfer-area { margin-block: 1rem; overflow-wrap: anywhere; }
fieldset { border: 0; min-width: 0; padding: 0; }
form { display: flex; flex-wrap: wrap; gap: .75rem; align-items: end; margin-block: .8rem; }
article { border-top: 1px solid currentColor; padding-block: .75rem; }
label { display: grid; gap: .25rem; max-width: 100%; }
select, input { width: 100%; min-width: 0; }
</style>
