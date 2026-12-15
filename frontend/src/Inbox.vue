<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount } from "vue";
import { Bell, X } from "@lucide/vue";
import { api } from "./api";
import { publicReference } from "./displayCode";
import { label } from "./navigation";
import { t } from "./i18n";
import { relativeTime, summary } from "./inboxText";
import { formatRoute, type View } from "./route";

const props=defineProps<{company:string;views:View[]}>();
type Events=Awaited<ReturnType<typeof api.inbox>>;
const events=ref<Events>([]);
const dialog=ref<HTMLDialogElement>();
const read=ref<string[]>([]);
const muted=ref<string[]>([]);
const onlyNew=ref(false);
const failed=ref(false);
const busy=ref(false);
const now = ref(Date.now());
const alerts = { lowStock: "catalog", quarantine: "catalog", sync: "finance" } as const;
const categories = computed(() => [
  ...props.views.filter(v => ["receiving", "orders", "catalog", "finance", "repairs"].includes(v))
    .map(v => ({ key: v, title: label(v) })),
  ...Object.entries(alerts).filter(([, view]) => props.views.includes(view))
    .map(([key]) => ({ key, title: t("inbox." + key) })),
]);
const category = (e: Events[number]) => Object.hasOwn(alerts, e.kind) ? e.kind : e.view;
const title = (e: Events[number]) => category(e) === e.view ? label(e.view) : t("inbox." + e.kind);
const enabled = computed(() => events.value.filter(e => props.views.includes(e.view) && !muted.value.includes(category(e))));
const unread=computed(()=>enabled.value.filter(e=>!read.value.includes(e.id)));
let revision=0;
let timer:ReturnType<typeof setInterval>;
async function load(){
  if(busy.value) return;
  busy.value=true;
  try {
    const [data,pref]=await Promise.all([api.inbox(props.company),api.preference(props.company,"alerts")]);
    now.value = Date.now();
    events.value=data;
    read.value=Array.isArray(pref.value.read)?pref.value.read:[];
    muted.value=Array.isArray(pref.value.muted)?pref.value.muted:[];
    revision=pref.revision;
    failed.value=false;
  } catch { failed.value=true; events.value=[]; }
  finally {busy.value=false;}
}
async function save(ids:string[], mute?:string){
  if(busy.value) return;
  busy.value=true;
  const next=[...new Set([...read.value,...ids])].slice(-400);
  const categories=mute?muted.value.includes(mute)?muted.value.filter(v=>v!==mute):[...muted.value,mute]:muted.value;
  try{
    const result=await api.savePreference(props.company,"alerts",revision,{read:next,muted:categories});
    revision=result.revision;
    read.value=next;
    muted.value=categories;
    failed.value=false;
  }catch{failed.value=true;}
  finally{busy.value=false;}
}
function follow(e:Events[number]){
  void save([e.id]);
  dialog.value?.close();
  const q = new URLSearchParams();
  if (e.view === "receiving") {
    q.set("delivery", e.delivery ?? e.label);
    q.set("shelf", e.shelf ?? "");
  } else if (e.product) q.set("reorder", e.product);
  else if (e.record) q.set("record", e.record);
  else if (e.query && (!(e.view === "orders" || e.view === "repairs") || publicReference(e.query))) q.set("q", e.query);
  if (e.invoice && e.view === "orders") q.set("invoice", e.invoice);
  location.hash=formatRoute({view:e.view,companyId:props.company})+"?"+q;
}
onMounted(()=>{load();timer=setInterval(()=>{if(!document.hidden) load();},30000);});
onBeforeUnmount(()=>clearInterval(timer));
</script>
<template>
  <button class="find" :aria-label="t('activityInbox')+' '+unread.length" @click="dialog?.showModal();load()"><Bell :size="18"/><b v-if="unread.length">{{ unread.length }}</b></button>
  <dialog ref="dialog" class="palette" :aria-label="t('activityInbox')">
    <header><strong class="grow">{{ t("activityInbox") }}</strong><button @click="dialog?.close()" :aria-label="t('cancel')"><X/></button></header>
    <section class="choices space-y-2">
      <button v-if="failed" @click="load">{{ t("syncFailed") }} · {{ t("retry") }}</button>
      <fieldset :disabled="busy" class="flex flex-wrap gap-4">
        <label v-for="v in categories" :key="v.key">
          <input type="checkbox" :checked="!muted.includes(v.key)" @change="save([],v.key)"/> {{ v.title }}
        </label>
        <label><input v-model="onlyNew" type="checkbox"/> {{ t("onlyNew") }}</label>
      </fieldset>
      <button v-if="unread.length" :disabled="busy" @click="save(unread.map(e=>e.id))">{{ t("seenAll") }}</button>
      <p v-if="!busy && !failed && !(onlyNew?unread:enabled).length">{{ t("emptyInbox") }}</p>
      <button v-for="event in (onlyNew?unread:enabled)" :key="event.id" :disabled="busy" @click="follow(event)">
        <b v-if="!read.includes(event.id)">●</b>
        <span class="min-w-0 grow text-start">
          <strong class="block">{{ title(event) }}</strong>
          <span class="break-words">{{ summary(event) }}</span>
        </span>
        <small class="shrink-0">{{ relativeTime(event.time, now) }}</small>
      </button>
    </section>
  </dialog>
</template>
