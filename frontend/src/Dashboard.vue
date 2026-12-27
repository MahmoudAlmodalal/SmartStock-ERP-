<script setup lang="ts">
import { orderLabel } from "./displayCode";
import { computed, onMounted, ref, watch } from "vue";
import { ArrowUpRight, Boxes, Layers, PackageCheck, ShoppingBag, Truck, LockKeyhole, Wallet, Receipt, Clock } from "@lucide/vue";
import { api, type OperationsSummary, type ShelfTotals, type ReorderRule, type Movement } from "./api";
import { displayDate, t, numberFormat, movementQuantityFormat, movementTimeLabel, dateFormat } from "./i18n";
import { icons, label } from "./navigation";
import { formatRoute, type View } from "./route";

const props = defineProps<{ companyId: string; role: string; views: View[]; selected: string;
  movements: Movement[]; movementBusy?: boolean; movementFailed: boolean; movementRefreshDisabled?: boolean;
  saving: boolean; saveFailed: boolean }>();
defineEmits<{ select: [value: string]; retry: [] }>();
const has = (v: View) => props.views.includes(v);
function movementShelfLink(movement: Movement) {
  if (!has("warehouse") || !movement.warehouse_id || !movement.location_id ||
      !movement.warehouse_name || !movement.location_code) return undefined;
  return formatRoute({ companyId: props.companyId, view: "warehouse" }) +
    "?" + new URLSearchParams({ warehouse: movement.warehouse_id, shelf: movement.location_id });
}
const tabs = computed(() => ["overview", "inventory", ...(has("orders") ? ["sales"] : []), ...(has("finance") ? ["finance"] : [])]);
const job = computed(() => tabs.value.includes(props.selected) ? props.selected : "overview");
const links = computed(() => {
  const groups: Record<string, View[]> = {
    sales: ["orders","quotes","repairs","reports"],
    finance: ["finance","reports","orders","quotes"],
    inventory: ["receiving","stock","warehouse","catalog"],
    overview: has("orders") ? ["orders","catalog","finance","reports"] :
      has("members") ? ["reports","members","stock","warehouse"] : ["receiving","stock","warehouse"],
  };
  return groups[job.value].filter(has);
});
const summary = ref<OperationsSummary>();
const stock = ref<ShelfTotals & { shelves: number }>();
const rules = ref<ReorderRule[]>();
const failed = ref(new Set<string>());
async function load(key: string) {
  failed.value.delete(key);
  try {
    if (key === "stock") stock.value = (await api.shelfContents(props.companyId)).totals;
    if (key === "summary") summary.value = await api.operationsSummary(props.companyId);
    if (key === "rules") rules.value = (await api.reorderRules(props.companyId)).rules.filter(r => r.suggested > 0);
  } catch { failed.value.add(key); }
}
onMounted(() => {
  load("stock");
  if (has("reports")) load("summary");
  if (has("catalog")) load("rules");
});
const num = (n: number | string) => numberFormat.value.format(Number(n));
const postings = computed<Record<string, OperationsSummary["sales"]>>(() => {
  if (!summary.value) return {} as Record<string, OperationsSummary["sales"]>;
  const sales = { reportSales: summary.value.sales };
  return job.value === "sales" ? sales : { ...sales, reportPurchases: summary.value.purchases };
});
const inventory = computed(() => ["overview","inventory"].includes(job.value));
const financial = computed(() => has("reports") && job.value !== "inventory");
const detail = ref("");
const waiting = ref<Awaited<ReturnType<typeof api.waitingOrderPreview>>>();
const previewFailed = ref(false);
let previewVersion = 0;
function destination(name: string): View {
  if (name === "reportOpenOrders" && has("orders")) return "orders";
  if (name.startsWith("stat")) return "warehouse";
  return "reports";
}
async function loadWaitingPreview() {
  const version = ++previewVersion;
  previewFailed.value = false;
  waiting.value = undefined;
  try {
    const result = await api.waitingOrderPreview(props.companyId);
    if (version === previewVersion) waiting.value = result;
  } catch {
    if (version === previewVersion) previewFailed.value = true;
  }
}
function preview(name: string) {
  ++previewVersion;
  detail.value = detail.value === name ? "" : name;
  previewFailed.value = false;
  waiting.value = undefined;
  if (detail.value && destination(name) === "orders") void loadWaitingPreview();
}
const available = computed(() => {
  const s = stock.value, o = summary.value;
  const items = [];
  if (financial.value && o) {
    if (job.value !== "finance") items.push({ icon: ShoppingBag, name: "reportOpenOrders", value: num(o.orders_waiting) });
    if (job.value !== "sales") items.push({ icon: Truck, name: "reportOpenPurchases", value: num(o.supplier_orders_waiting) });
    if (o.stock.value != null && job.value !== "sales") items.push({ icon: Wallet, name: "reportStockValue", value: num(o.stock.value) + " " + o.stock.currency });
  }
  if (inventory.value && s) {
    items.push({ icon: PackageCheck, name: "statAvailable", value: num(s.available) });
    if (!financial.value) items.push({ icon: Boxes, name: "statOnHand", value: num(s.on_hand) },
      { icon: LockKeyhole, name: "statReserved", value: num(s.reserved) },
      { icon: Layers, name: "statShelves", value: num(s.shelves) });
  }
  return items;
});
type Layout = {hidden:string[]; order:string[]; wide:string[]};
const emptyLayout = ():Layout=>({hidden:[],order:[],wide:[]});
const layout = ref(emptyLayout());
const template = ref(emptyLayout());
const personalRev = ref(0), templateRev = ref(0);
const ready = ref(false), updating = ref(false), layoutStatus = ref("");
let version = 0;
const layoutReadFailed = ref(false);
async function loadLayout(key: string) {
  const token = ++version;
  layoutReadFailed.value = false;
  try {
    const [p,s]=await Promise.all(["personal","template"].map(kind=>api.preference(props.companyId,kind+"-"+key)));
    if(token!==version) return;
    personalRev.value=p.revision;
    templateRev.value=s.revision;
    layout.value={...emptyLayout(),...p.value};
    template.value={...emptyLayout(),...s.value};
    ready.value=true;
  } catch { if (token === version) layoutReadFailed.value = true; }
}
watch(job, key => {
  ++previewVersion;
  ready.value = false;
  layout.value = emptyLayout();
  layoutStatus.value = detail.value = "";
  void loadLayout(key);
}, { immediate: true });
const ordered = computed(()=>{
  const rank=(id:string)=>layout.value.order.includes(id)?layout.value.order.indexOf(id):99;
  return [...available.value].sort((a,b)=>rank(a.name)-rank(b.name));
});
const metrics=computed(()=>ordered.value.filter(m=>!layout.value.hidden.includes(m.name)));
function move(index:number,delta:number) {
  const ids=ordered.value.map(m=>m.name);
  ids.splice(index+delta,0,...ids.splice(index,1));
  layout.value.order=ids;
}
async function persist(shared=false) {
  const token=version;
  const rev=shared?templateRev:personalRev;
  updating.value=true;
  try {
    const saved=await api.savePreference(props.companyId,(shared?"template-":"personal-")+job.value,rev.value,layout.value);
    if(token!==version) return;
    rev.value=saved.revision;
    if(shared) template.value={...emptyLayout(),...saved.value};
    layoutStatus.value="layoutSaved";
  } catch { if(token===version) layoutStatus.value="syncFailed"; }
  finally { updating.value=false; }
}
</script>

<template>
  <div class="dashboard" data-test="dashboard">
    <div class="dash-heading">
      <div><small>{{ t("role" + role.replaceAll(" ", "")) }}</small><h2>{{ t("navHome") }}</h2></div>
      <div class="view-switch" role="group" :aria-label="t('workspace')">
        <button v-for="tab in tabs" :key="tab" :disabled="saving" :aria-pressed="job === tab"
          :data-test="'dashboard-' + tab" @click="$emit('select', tab)">{{ t(tab === "finance" ? "navFinance" : tab) }}</button>
      </div>
    </div>
    <button v-if="saveFailed" role="alert" class="text-start underline" @click="$emit('select', job)">{{ t("syncFailed") }}</button>
    <div v-for="part in failed" :key="part" role="alert" class="panel">
      {{ t(part === "rules" ? "reorderTitle" : part === "stock" ? "navStock" : "navReports") }} · {{ t("loadFailed") }}
      <button class="underline" @click="load(part)">{{ t("retry") }}</button>
    </div>
    <div v-if="layoutReadFailed" class="panel">
      <p role="alert">{{ t("customLayout") }} · {{ t("loadFailed") }}</p>
      <button type="button" class="action" data-test="dashboard-layout-retry"
        @click="layoutReadFailed && loadLayout(job)">{{ t("retry") }}</button>
    </div>
    <details v-if="ready" class="panel">
      <summary class="cursor-pointer">{{ t("customLayout") }}</summary>
      <fieldset :disabled="updating">
        <div class="dash-row flex-wrap" v-for="(widget,i) in ordered" :key="widget.name">
          <label><input v-model="layout.hidden" type="checkbox" :value="widget.name" @change="detail=''" /> {{ t("hideMetric") }} {{ t(widget.name) }}</label>
          <label><input v-model="layout.wide" type="checkbox" :value="widget.name"/> {{ t("wideMetric") }}</label>
          <button class="action" :disabled="!i" :aria-label="t(widget.name)+' ↑'" @click="move(i,-1)">↑</button>
          <button class="action" :disabled="i===ordered.length-1" :aria-label="t(widget.name)+' ↓'" @click="move(i,1)">↓</button>
        </div>
        <div class="flex flex-wrap gap-2 mt-3">
          <button class="action primary" @click="persist()">{{ t("save") }}</button>
          <button class="action" @click="layout=emptyLayout()">{{ t("resetLayout") }}</button>
          <button v-if="templateRev" class="action" @click="layout=JSON.parse(JSON.stringify(template))">{{ t("layoutTemplate") }}</button>
          <button v-if="has('members')" class="action" @click="persist(true)">{{ t("publishLayout") }}</button>
        </div>
      </fieldset>
      <small role="status" v-if="layoutStatus">{{ t(layoutStatus) }}</small>
    </details>
    <p v-if="!available.length && !failed.size" role="status">{{ t("loading") }}</p>
    <dl class="metrics">
      <div v-for="m in metrics" :key="m.name" class="panel" :style="layout.wide.includes(m.name)?{gridColumn:'1 / -1'}:{}">
        <dt><button :aria-expanded="detail === m.name" @click="preview(m.name)"><component :is="m.icon" :size="19" />{{ t(m.name) }}</button></dt><dd class="num">{{ m.value }}</dd>
      </div>
    </dl>
    <section v-if="detail && metrics.some(m => m.name === detail)" class="panel" data-test="metric-preview">
      <div class="summary-heading">
        <strong>{{ t(detail) }}</strong>
        <a :href="formatRoute({companyId,view:destination(detail)}) + (destination(detail) === 'orders' ? '?stage=waiting' : '')">{{ t("viewAll") }} · {{ label(destination(detail)) }}</a>
      </div>
      <template v-if="destination(detail) === 'orders'">
        <div v-if="previewFailed" class="space-y-2">
          <p role="alert">{{ t("loadFailed") }}</p>
          <button type="button" class="action" data-test="waiting-preview-retry" @click="previewFailed && loadWaitingPreview()">{{ t("retry") }}</button>
        </div>
        <p v-else-if="!waiting" role="status">{{ t("loading") }}</p>
        <p v-else-if="!waiting.total">{{ t("ordersEmpty") }}</p>
        <a v-for="row in waiting?.orders" :key="row.order_id" class="dash-row"
          :href="formatRoute({companyId,view:'orders'}) + '?record=' + encodeURIComponent(row.order_id)">
          <b class="code">{{ orderLabel(row) }}</b><bdi>{{ [row.seller_account, row.marketplace].filter(Boolean).join(" · ") }}</bdi>
        </a>
      </template>
      <template v-else-if="destination(detail) === 'warehouse' && stock">
        <p>{{ t("statShelves") }} {{ num(stock.shelves) }} · {{ t("statOnHand") }} {{ num(stock.on_hand) }} · {{ t("statReserved") }} {{ num(stock.reserved) }} · {{ t("statAvailable") }} {{ num(stock.available) }}</p>
      </template>
      <p v-else-if="summary">{{ t("reportOpenOrders") }} {{ num(summary.orders_waiting) }} · {{ t("reportOpenPurchases") }} {{ num(summary.supplier_orders_waiting) }} · {{ t("statOnHand") }} {{ num(summary.stock.on_hand) }}</p>
    </section>
    <div class="dash-columns">
      <section class="panel shortcuts">
        <h3>{{ t("shortcuts") }}</h3>
        <a v-for="v in links" :key="v" :href="formatRoute({companyId, view:v})">
          <component :is="icons[v]" :size="20"/>{{ label(v) }}<ArrowUpRight class="ms-auto" :size="17"/>
        </a>
      </section>
      <section v-if="financial && summary" class="panel">
        <h3><Receipt :size="19"/>{{ t("navReports") }}</h3>
        <p class="subtle" data-test="dashboard-report-period" dir="ltr">{{ displayDate(summary.period_start) }} – {{ displayDate(summary.period_end) }}</p>
        <dl v-for="(rows, name) in postings" :key="name" class="dash-row">
          <dt>{{ t(name) }}</dt><dd v-if="!rows.length" class="subtle">{{ t("reportNoPostings") }}</dd>
          <dd v-for="r in rows" :key="r.currency" class="num">{{ num(r.total) }} {{ r.currency }}</dd>
            <dd v-if="rows[0]?.base_currency">{{ t("quickTotal") }} · {{ num(rows[0].base_total!) }} {{ rows[0].base_currency }}</dd>
        </dl>
      </section>
      <section v-if="inventory" class="panel" data-test="dashboard-movements">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3><Clock :size="19"/>{{ t("recentStockMovements") }}</h3>
          <button type="button" class="action" :disabled="movementRefreshDisabled" :aria-disabled="movementBusy ? 'true' : undefined"
            :data-test="movementFailed && !movementBusy ? 'dashboard-movement-retry' : 'dashboard-movement-refresh'"
            @click="!movementBusy && !movementRefreshDisabled && $emit('retry')">{{ t(movementFailed && !movementBusy ? "retry" : "refreshLatestMovements") }}</button>
        </div>
        <p v-if="movementBusy" role="status" class="subtle">{{ t("loading") }}</p>
        <p v-else-if="movementFailed" role="alert" class="subtle">{{ t("loadFailed") }}</p>
        <p v-else-if="!movements.length" class="subtle">{{ t("noStockMovements") }}</p>
        <template v-else>
          <div v-for="m in movements.slice(0,5)" :key="m.movement_id" class="dash-row flex-wrap" data-test="dashboard-movement">
            <span class="min-w-0 break-words">
              <bdi class="code">{{ m.sku || "–" }}</bdi>
              <template v-if="m.warehouse_name || m.location_code">
                ·
                <a v-if="movementShelfLink(m)" :href="movementShelfLink(m)" class="underline"
                  :aria-label="t('openMovementShelf', { warehouse: m.warehouse_name ?? '', shelf: m.location_code ?? '' })"
                  data-test="dashboard-movement-shelf">{{ m.warehouse_name }} · <bdi>{{ m.location_code }}</bdi></a>
                <span v-else class="subtle">{{ m.warehouse_name }}<template v-if="m.warehouse_name && m.location_code"> · </template><bdi v-if="m.location_code">{{ m.location_code }}</bdi></span>
              </template>
            </span>
            <span class="subtle"><template v-if="m.actor">{{ m.actor }} · </template><bdi><time :datetime="m.posted_at">{{ movementTimeLabel(m.posted_at, m.posted_at_site) }}</time></bdi></span>
            <b class="num"><bdi>{{ movementQuantityFormat.format(Number(m.quantity)) }} {{ m.unit }}</bdi></b>
          </div>
        </template>
      </section>
      <section v-if="inventory && rules?.length" class="panel">
        <h3>{{ t("reorderTitle") }}</h3>
        <div v-for="r in rules" :key="r.product_id" class="dash-row"><span class="code">{{ r.sku }}</span><b>{{ num(r.suggested) }}</b></div>
      </section>
    </div>
  </div>
</template>
