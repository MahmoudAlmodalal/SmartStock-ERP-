import { onBeforeUnmount, onMounted, ref, watch, type Ref } from "vue";
import { api,ApiError } from "./api";

export function useDraft(company:string, category:string, fields:Record<string,Ref>) {
  const status = ref("");
  const canRetryRead = ref(false);
  let active = true, reading = false;
  const snapshot = () => JSON.stringify(Object.fromEntries(Object.entries(fields).map(([k,r])=>[k,r.value])));
  const original = snapshot();
  let revision = -1, saving = false, dirty = false, restoring = false;
  let timer:ReturnType<typeof setTimeout>;
  async function save() {
    clearTimeout(timer);
    if (saving || !dirty || revision<0) return;
    const data = snapshot();
    saving = true;
    try {
      const result = await api.savePreference(company,category,revision,{schema:1,fields:JSON.parse(data)});
      revision = result.revision;
      dirty = snapshot() !== data;
      status.value = dirty ? "draftDirty" : "draftSaved";
      if (dirty) timer=setTimeout(save,0);
    } catch(e) { status.value = e instanceof ApiError && e.status===409?"conflictDraft":"syncFailed"; }
    finally { saving=false; }
  }
  watch(snapshot,()=>{
    if (restoring) return;
    dirty=true;
    if (!(revision < 0 && status.value === "conflictDraft")) status.value="draftDirty";
    clearTimeout(timer);
    timer=setTimeout(save,550);
  },{flush:"sync"});
  function warn(event:BeforeUnloadEvent) {
    if (dirty) { event.preventDefault(); event.returnValue=true; }
  }
  async function readDraft() {
    if (reading || !active) return;
    reading = true;
    canRetryRead.value = false;
    try {
      const stored=await api.preference(company,category);
      if (!active) return;
      if (stored.revision) {
        const data=stored.value.fields as Record<string,unknown>;
        if (dirty || original!==snapshot()) {
          status.value = "conflictDraft";
          return;
        }
        if (stored.value.schema!==1 || !data ||
            Object.entries(fields).some(([k,r])=>typeof data[k]!==typeof r.value ||
              (Array.isArray(r.value) && (!Array.isArray(data[k]) || data[k].some(l=>!l || typeof l.product_id!=="string" || !Number.isInteger(l.quantity)))))) {
          status.value="syncFailed"; return;
        }
        restoring=true;
        for(const [k,r] of Object.entries(fields)) r.value=data[k];
        restoring=false;
        status.value="draftRestored";
      }
      revision=stored.revision;
      if (dirty) await save();
      else if (!stored.revision) status.value = "";
    } catch (e) {
      if (!active) return;
      status.value = "syncFailed";
      canRetryRead.value = !(e instanceof ApiError) || e.uncertain || e.status >= 500;
    } finally { reading = false; }
  }
  const retryRead = () => { if (canRetryRead.value) void readDraft(); };
  onMounted(()=>{
    window.addEventListener("beforeunload",warn);
    void readDraft();
  });
  onBeforeUnmount(()=>{active=false;window.removeEventListener("beforeunload",warn); void save();});
  return { status, canRetryRead, retryRead };
}
