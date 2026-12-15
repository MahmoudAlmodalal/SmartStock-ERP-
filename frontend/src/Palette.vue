<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { orderLabel } from "./displayCode";
import { Search, Star, X } from "@lucide/vue";
import { api, type Product, type Order } from "./api";
import { t } from "./i18n";
import { icons, label } from "./navigation";
import type { View } from "./route";

const props = defineProps<{ views: View[]; company: string; login: string }>();
const emit = defineEmits<{ navigate: [view: View, query: string]; receive: [product: Product] }>();
const dialog = ref<HTMLDialogElement>();
const input = ref<HTMLInputElement>();
const term = ref("");
const other = ref<{view:View;name:string;query:string}[]>([]);
const products = ref<Product[]>([]);
const orders = ref<Order[]>([]);
const loading = ref(false);
const failed = ref(false);
const key = "smartstock:favorites:" + props.company + ":" + props.login;
const favorites = ref((localStorage.getItem(key) ?? "").split(","));
const pages = computed(() => props.views.filter(v => label(v).toLowerCase().includes(term.value.trim().toLowerCase()))
  .sort((a,b) => Number(favorites.value.includes(b)) - Number(favorites.value.includes(a))));
function favorite(view: View) {
  favorites.value = favorites.value.includes(view) ? favorites.value.filter(v => v !== view) : [...favorites.value, view];
  localStorage.setItem(key, favorites.value.join(","));
}
function open() {
  dialog.value?.showModal();
  nextTick(() => input.value?.focus());
}
function jump(v: View, q = "") {
  dialog.value?.close();
  emit("navigate",v,q);
}
async function enter(){
  const code=term.value.trim();
  if (!code) return;
  try{
    const result=await api.products(props.company,code,true);
    if(term.value.trim()!==code || !dialog.value?.open) return;
    if(result.total===1) jump(props.views.includes("catalog")?"catalog":"stock",result.products[0].sku);
    else if(result.total>1) products.value=result.products;
    else if(orders.value.length===1) jump("orders",orderLabel(orders.value[0]));
    else if(pages.value.length===1) jump(pages.value[0]);
  }catch{failed.value=true;}
}
function hotkey(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    open();
  }
}
onMounted(() => window.addEventListener("keydown", hotkey));
onUnmounted(() => window.removeEventListener("keydown", hotkey));
watch(term, (value, _, cleanup) => {
  products.value = [];
  other.value=[];
  orders.value = [];
  failed.value = false;
  const q = value.trim();
  loading.value = !!q;
  if (!q) return;
  let active = true;
  const timer = setTimeout(async () => {
    try {
      const [p,o,locations,repairs,sales] = await Promise.all([
        api.products(props.company,q),
        props.views.includes("orders") ? api.orders(props.company,1,"","",q) : null,
        api.shelfContents(props.company,q),
        props.views.includes("repairs") ? api.repairs(props.company,1,"",q):null,
        props.views.includes("quotes") ? api.sales(props.company,q):null,
      ]);
      if (active) {
        products.value = p.products.slice(0,5);
        other.value=[
          ...locations.shelves.slice(0,4).map(s=>({view:"warehouse" as const,name:s.warehouse_name+" · "+s.location_code,query:s.location_code})),
          ...(repairs?.repairs??[]).slice(0,4).map(r=>({view:"repairs" as const,name:[r.display_code,r.device,r.serial_number].filter(Boolean).join(" · "),query:r.display_code || r.serial_number})),
          ...(sales?.quotes??[]).slice(0,4).map(r=>({view:"quotes" as const,name:(sales?.customers.find(c=>c.customer_id===r.customer_id)?.display_name??"")+" · "+r.total+" "+r.currency,query:r.quote_id})),
        ];
        orders.value = o?.orders.slice(0,5) ?? [];
      }
    } catch { if (active) failed.value = true; }
    finally { if (active) loading.value = false; }
  },180);
  cleanup(() => { active = false; clearTimeout(timer); });
});
</script>
<template>
  <button class="find" data-test="palette-open" :aria-label="t('globalSearch')" @click="open"><Search :size="18"/><span>{{ t('globalSearch') }}</span><kbd>Ctrl K</kbd></button>
  <dialog class="palette" ref="dialog" :aria-label="t('globalSearch')" @close="term = ''">
    <header><Search :size="20"/><input ref="input" @keydown.enter.prevent="enter" v-model="term" type="search" :aria-label="t('globalSearch')" :placeholder="t('globalSearch')"/>
      <button :aria-label="t('cancel')" @click="dialog?.close()"><X :size="20"/></button></header>
    <div class="choices">
      <p v-if="failed" role="alert">{{ t('loadFailed') }}</p>
      <p v-if="loading" role="status">{{ t('loading') }}</p>
      <div v-for="p in products" :key="p.product_id">
        <button @click="jump(views.includes('catalog') ? 'catalog' : 'stock',p.sku)"><b class="code">{{ p.sku }}</b>{{ p.name }}</button>
        <button v-if="views.includes('receiving')" @click="dialog?.close(); emit('receive',p)">{{ t('navReceiving') }}</button>
      </div>
      <button v-for="o in orders" :key="o.order_id" @click="jump('orders',orderLabel(o))">{{ t('navOrders') }} · {{ orderLabel(o) }}</button>
      <button v-for="item in other" :key="item.view+item.name+item.query" @click="jump(item.view,item.query)"><component :is="icons[item.view]" :size="18"/>{{ label(item.view) }} · {{ item.name }}</button>
      <template v-if="term.trim()">
        <button v-for="v in views.filter(x=>['stock','warehouse','orders','catalog','repairs','quotes'].includes(x))" :key="v" @click="jump(v,term.trim())"><component :is="icons[v]" :size="17"/>{{ label(v) }} · {{ term }}</button>
      </template>
      <div v-for="v in pages" :key="v">
        <button @click="jump(v)"><component :is="icons[v]" :size="18"/>{{ label(v) }}</button>
        <button :aria-pressed="favorites.includes(v)" :aria-label="t('favorite')+' '+label(v)" @click="favorite(v)"><Star :size="17" :fill="favorites.includes(v)?'currentColor':'none'"/></button>
      </div>
    </div>
  </dialog>
</template>
