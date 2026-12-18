<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount } from "vue";
import { Bell, X } from "@lucide/vue";
import { api, ApiError } from "./api";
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
const category = (e: Events[number]) => e.kind && Object.hasOwn(alerts, e.kind) ? e.kind : e.view;
const title = (e: Events[number]) => category(e) === e.view ? label(e.view) : t("inbox." + e.kind);
const ready=ref(false);
const canSave=computed(()=>ready.value&&!failed.value&&!busy.value);
const enabled = computed(() => events.value.filter(e => props.views.includes(e.view) && !muted.value.includes(category(e))));
const unread=computed(()=>enabled.value.filter(e=>!read.value.includes(e.id)));
let revision=0;
let timer:ReturnType<typeof setInterval>;
function handleFailure(failure: unknown) {
  failed.value = true;
  if (failure instanceof ApiError && (
    failure.status === 401 || failure.status === 403 ||
    ["authentication_required", "permission_denied", "company_inactive"].includes(failure.code)
  )) {
    events.value = [];
    read.value = [];
    muted.value = [];
    revision = 0;
    ready.value = false;
  }
}
function checkAccess<T>(request: Promise<T>): Promise<T> {
  return request.catch(failure => {
    handleFailure(failure);
    throw failure;
  });
}
async function load(){
  if(busy.value) return;
  busy.value=true;
  try {
    const [data, pref] = await Promise.allSettled([
      checkAccess(api.inbox(props.company)), checkAccess(api.preference(props.company, "alerts")),
    ]);
    now.value = Date.now();
    if (data.status !== "fulfilled" || pref.status !== "fulfilled") return;
    events.value = data.value;
    read.value = Array.isArray(pref.value.value.read) ? pref.value.value.read : [];
    muted.value = Array.isArray(pref.value.value.muted) ? pref.value.value.muted : [];
    revision = pref.value.revision;
    ready.value=true;
    failed.value=false;
  } catch (failure) { handleFailure(failure); }
  finally {busy.value=false;}
}
async function save(ids:string[], mute?:string){
  if(!canSave.value) return;
  busy.value=true;
  const next=[...new Set([...read.value,...ids])].slice(-400);
  const categories=mute?muted.value.includes(mute)?muted.value.filter(v=>v!==mute):[...muted.value,mute]:muted.value;
  try{
    const result=await api.savePreference(props.company,"alerts",revision,{read:next,muted:categories});
    revision=result.revision;
    read.value=next;
    muted.value=categories;
    failed.value=false;
  }catch(failure){handleFailure(failure);}
  finally{busy.value=false;}
}
function toggleMute(event: Event, view: string) {
  // Keep the control in sync with the acknowledged server preference.
  (event.currentTarget as HTMLInputElement).checked = !muted.value.includes(view);
  void save([], view);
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
      <button v-if="failed" :disabled="busy" data-test="inbox-retry" @click="load">{{ t("syncFailed") }} · {{ t("retry") }}</button>
      <fieldset :disabled="!canSave" class="flex flex-wrap gap-4">
        <label v-for="v in categories" :key="v.key">
          <input type="checkbox" :checked="!muted.includes(v.key)" :data-test="'inbox-mute-'+v.key" @change="toggleMute($event,v.key)"/> {{ v.title }}
        </label>
        <label><input v-model="onlyNew" type="checkbox"/> {{ t("onlyNew") }}</label>
      </fieldset>
      <button v-if="unread.length" :disabled="!canSave" data-test="inbox-mark-all" @click="save(unread.map(e=>e.id))">{{ t("seenAll") }}</button>
      <p v-if="!busy && !failed && !(onlyNew?unread:enabled).length">{{ t("emptyInbox") }}</p>
      <button v-for="event in (onlyNew?unread:enabled)" :key="event.id" :disabled="busy" @click="follow(event)">
        <b v-if="!read.includes(event.id)">●</b>
        <span class="min-w-0 grow text-start">
          <strong class="block">{{ title(event) }}</strong>
          <span class="break-words">{{ summary(event) }}</span>
        <small v-if="event.source"><bdi>{{ event.source }}</bdi></small>
        </span>
        <small class="shrink-0">{{ relativeTime(event.time, now) }}</small>
      </button>
    </section>
  </dialog>
</template>
