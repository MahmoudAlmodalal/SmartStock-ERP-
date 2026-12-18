<script setup lang="ts" generic="T extends object">
import { computed,onMounted,ref } from "vue";
import EmailText from "./EmailText.vue";
import { api } from "./api";
import { t,locale } from "./i18n";
type Column={id:string;title:string;value:(row:T)=>string|number;display?:(row:T)=>string};
type Sort={id:string;desc:boolean};
type Setting={id:string;hidden:boolean;width:number};
const props=defineProps<{company:string;category:string;columns:Column[];rows:T[];identify:(row:T)=>string;test:string}>();
const defaults=()=>props.columns.map(c=>({id:c.id,hidden:false,width:0}));
const settings=ref<Setting[]>(defaults());
const keys=ref<Sort[]>([]);
const pinned=ref("");
const filters=ref<Record<string,string>>({});
const status=ref("");
const version=ref(-1);
const saving=ref(false);
const shown=computed(()=>settings.value.filter(s=>!s.hidden).sort((a,b)=>Number(b.id===pinned.value)-Number(a.id===pinned.value))
  .map(s=>({...s,...props.columns.find(c=>c.id===s.id)!})));
const visible=computed(()=>{
  const compare=new Intl.Collator(locale.value,{numeric:true,sensitivity:"base"});
  const rows=props.rows.filter(row=>shown.value.every(c=>String(c.value(row)).toLowerCase().includes((filters.value[c.id]??"").toLowerCase())));
  return rows.sort((a,b)=>{
    for (const key of keys.value){
      const col=shown.value.find(c=>c.id===key.id);
      if(!col) continue;
      const left=col.value(a),right=col.value(b);
      const result=typeof left==="number" && typeof right==="number"?left-right:compare.compare(String(left),String(right));
      if(result) return key.desc?-result:result;
    }
    return 0;
  });
});
function sort(id:string){
  const key=keys.value.find(k=>k.id===id);
  if(!key) keys.value.push({id,desc:false});
  else if(!key.desc) key.desc=true;
  else keys.value=keys.value.filter(k=>k.id!==id);
}
function order(id:string){
  const i=keys.value.findIndex(k=>k.id===id);
  return i<0?"":(keys.value[i].desc?"↓":"↑")+(i+1);
}
function move(i:number,d:number){
  settings.value.splice(i+d,0,...settings.value.splice(i,1));
}
function clear(){
  settings.value=defaults();
  keys.value=[];
  pinned.value="";
  filters.value={};
}
onMounted(async()=>{
  try{
    const {revision,value}=await api.preference(props.company,props.category);
    version.value=revision;
    if(!revision) return;
    const ids=props.columns.map(c=>c.id);
    const list=value.settings;
    if(!Array.isArray(list)||!list.length||
       list.some(s=>!s||!ids.includes(s.id)||typeof s.hidden!=="boolean"||!Number.isInteger(s.width)||s.width<0||s.width>500)||
       new Set(list.map(s=>s.id)).size!==list.length||!list.some(s=>!s.hidden)) return;
    // Preserve older layouts when a new column is introduced.
    const stored = new Set(list.map(s => s.id));
    settings.value=[...list,...defaults().filter(setting=>!stored.has(setting.id))];
    if(Array.isArray(value.keys)) keys.value=value.keys.filter(k=>ids.includes(k?.id)&&typeof k.desc==="boolean");
    if(typeof value.pinned==="string" && ids.includes(value.pinned)) pinned.value=value.pinned;
  }catch{status.value="syncFailed";}
});
async function save(){
  saving.value=true;
  try{
    const data=await api.savePreference(props.company,props.category,version.value,{settings:settings.value,keys:keys.value,pinned:pinned.value});
    version.value=data.revision;
    status.value="layoutSaved";
  }catch{status.value="syncFailed";}
  finally{saving.value=false;}
}
</script>
<template>
  <details class="my-3">
    <summary class="cursor-pointer">{{ t("currentPage") }} · {{ visible.length }} / {{ rows.length }}</summary>
    <fieldset class="space-y-2 py-2" :disabled="saving">
      <div class="flex gap-2 flex-wrap items-center" v-for="(s,i) in settings" :key="s.id">
        <label><input type="checkbox" v-model="s.hidden" :disabled="shown.length===1&&!s.hidden"/> {{ t("hideMetric") }} {{ columns.find(c=>c.id===s.id)?.title }}</label>
        <label><input type="checkbox" :checked="pinned===s.id" @change="pinned=pinned===s.id?'':s.id"/> {{ t("pinColumn") }}</label>
        <input type="range" min="0" max="500" step="25" v-model.number="s.width" :aria-label="t('columnWidth')+' '+s.id"/>
        <button class="action" :disabled="i===0" @click="move(i,-1)" :aria-label="s.id+' ↑'">↑</button>
        <button class="action" :disabled="i===settings.length-1" @click="move(i,1)" :aria-label="s.id+' ↓'">↓</button>
        <input v-if="!s.hidden" type="search" class="field" v-model="filters[s.id]" :aria-label="t('currentPage')+' '+s.id" :placeholder="columns.find(c=>c.id===s.id)?.title"/>
      </div>
      <button class="action" :disabled="version<0" @click="save">{{ t("save") }}</button>
      <button class="action" @click="clear">{{ t("resetLayout") }}</button>
      <small v-if="status" role="status">{{ t(status) }}</small>
    </fieldset>
  </details>
  <div class="overflow-x-auto">
    <table class="w-full text-sm">
      <thead><tr>
        <th v-for="c in shown" :key="c.id" :class="{pinned:pinned===c.id}" class="text-start" :style="c.width?{minWidth:c.width+'px'}:{}">
          <button @click="sort(c.id)">{{ c.title }} {{ order(c.id) }}</button>
        </th>
        <th v-if="$slots.actions"></th>
      </tr></thead>
      <tbody>
        <tr v-for="row in visible" :key="identify(row)" class="border-t" :data-test="test">
          <td :data-column="c.id" v-for="c in shown" :key="c.id" :class="{pinned:pinned===c.id,code:c.id==='sku',num:typeof c.value(row)==='number'}">
            <EmailText v-if="c.id==='actor'" :address="String(c.value(row))" />
            <template v-else>{{ c.display?c.display(row):c.value(row) }}</template>
          </td>
          <td v-if="$slots.actions" class="text-end whitespace-nowrap"><slot name="actions" :row="row"/></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
<style scoped>
@media(min-width:761px){.pinned{position:sticky;inset-inline-start:0;background:var(--surface);z-index:1}th.pinned{z-index:2}}
</style>
