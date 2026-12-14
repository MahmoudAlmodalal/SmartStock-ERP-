<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from "vue";
import { api, ApiError, type Product } from "./api";
import { t,locale } from "./i18n";

const props=defineProps<{company:string;rows:Product[];query:string}>();
const emit=defineEmits<{refresh:[]}>();
const selected=ref(new Map<string,Product>());
const batch=ref<Product[]>([]);
const issues=ref(new Map<string,string>());
const enabled=ref(false);
const busy=ref(false);
const processed=ref(0);
const error=ref("");
const action=computed(()=>t(enabled.value?"restore":"archive"));
let closed=false;
onBeforeUnmount(()=>{closed=true;});
function select(p:Product) {
  if(selected.value.has(p.product_id)) selected.value.delete(p.product_id);
  else selected.value.set(p.product_id,p);
}
async function selectAll(){
  const term=props.query;
  const chosen=new Map<string,Product>();
  busy.value=true;
  error.value="";
  try{
    for(let page=1;!closed;page++){
      const result=await api.catalog(props.company,term,undefined,page);
      result.products.forEach(p=>chosen.set(p.product_id,p));
      if(page*100>=result.total){
        if(term!==props.query || chosen.size!==result.total) throw new Error();
        selected.value=chosen;
        break;
      }
    }
  }catch{error.value=t("loadFailed");}
  finally{busy.value=false;}
}
function preview(active:boolean){
  enabled.value=active;
  batch.value=[...selected.value.values()].filter(p=>p.active!==active);
  processed.value=0;
  issues.value.clear();
}
async function apply(){
  busy.value=true;
  error.value="";
  processed.value=0;
  issues.value.clear();
  for(const p of batch.value){
    if(closed) break;
    try{
      if(!p.revision) throw new Error();
      await api.updateProduct({company_id:props.company,product_id:p.product_id,active:Number(enabled.value),revision:p.revision});
      selected.value.delete(p.product_id);
    }catch(e){
      issues.value.set(p.product_id,e instanceof ApiError?(e.status===409?t("conflictDraft"):t("errors."+e.code)):t("loadFailed"));
      if(!(e instanceof ApiError)||e.uncertain||[401,403].includes(e.status)) break;
    }
    processed.value++;
  }
  batch.value=batch.value.filter(p=>selected.value.has(p.product_id));
  busy.value=false;
  if(!closed) emit("refresh");
}
function download(failed=false){
  const cells=[["SKU",t("productName"),t("memberStatus"),...(failed?["Error"]:[])],
    ...[...selected.value.values()].filter(p=>!failed||issues.value.has(p.product_id)).map(p=>[p.sku,p.name,t(p.active?"memberActive":"archived"),...(failed?[issues.value.get(p.product_id)!]:[])])];
  const csv=cells.map(row=>row.map(cell=>'"'+(/^[\s=+@-]/.test(cell)?"'":"")+cell.replaceAll('"','""')+'"').join(",")).join("\r\n");
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
  a.download=failed?"catalog-errors.csv":"catalog.csv";
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
async function downloadWorkbook(){
  busy.value=true;
  error.value="";
  try{
    const file=await api.exportProducts(props.company,[...selected.value.keys()],locale.value);
    if(closed) return;
    const anchor=document.createElement("a");
    anchor.download="catalog.xlsx";
    anchor.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(file),c=>c.charCodeAt(0))],
      {type:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}));
    anchor.click();
    setTimeout(()=>URL.revokeObjectURL(anchor.href),1000);
  } catch {error.value=t("loadFailed");}
  finally{busy.value=false;}
}
function printRows(){window.print();}
</script>
<template>
  <details class="my-3 batch-tools">
    <summary class="cursor-pointer">{{ t("tableOptions") }} · {{ selected.size }}</summary>
    <fieldset class="space-y-2" :disabled="busy">
      <div v-if="!batch.length" class="flex gap-2 flex-wrap">
        <button type="button" class="action" @click="rows.forEach(p=>selected.set(p.product_id,p))">{{ t("selectPage") }}</button>
        <button class="action" @click="selectAll">{{ t("allResults") }}</button>
        <button class="action" @click="selected.clear()">{{ t("clearRows") }}</button>
        <button class="action" :disabled="!selected.size" @click="download()">{{ t("exportSelection") }} CSV</button>
        <button class="action" :disabled="!selected.size || selected.size>5000" @click="downloadWorkbook">Excel</button>
        <button class="action" :disabled="!selected.size" @click="printRows">{{ t("printRows") }}</button>
        <button v-for="active in [false,true]" :key="String(active)" class="action" :disabled="![...selected.values()].some(p=>p.active!==active)" @click="preview(active)">{{ t("reviewRows") }} · {{ t(active?"restore":"archive") }}</button>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="max-h-64 overflow-auto">
        <label v-for="p in (batch.length?batch:rows)" :key="p.product_id" class="block py-2 border-b">
          <input v-if="!batch.length" type="checkbox" :checked="selected.has(p.product_id)" @change="select(p)"/>
          {{ p.sku }} · {{ p.name }} · {{ t(p.active?'memberActive':'archived') }}
          <b v-if="batch.length"> → {{ action }}</b>
          <span role="alert" v-if="issues.has(p.product_id)"> · {{ issues.get(p.product_id) }}</span>
        </label>
      </div>
      <p v-if="processed" role="status">{{ processed }} · {{ issues.size }} ✕</p>
      <template v-if="batch.length">
        <button class="action" @click="batch=[]">{{ t("cancel") }}</button>
        <button class="action primary" @click="apply">{{ t("applyRows") }} ({{ batch.length }})</button>
        <button v-if="issues.size" class="action" @click="download(true)">{{ t("downloadFailures") }}</button>
      </template>
    </fieldset>
    <Teleport to="body"><div v-if="selected.size" class="print-selection"><p v-for="p in selected.values()" :key="p.product_id">{{ p.sku }} · {{ p.name }} · {{ t(p.active?'memberActive':'archived') }}</p></div></Teleport>
  </details>
</template>
<style>
.print-selection{display:none}
@media print{body:has(.print-selection) #app{display:none}.print-selection{display:block}.print-selection p{break-inside:avoid}}
</style>
