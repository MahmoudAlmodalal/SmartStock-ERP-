import {api} from "./api";
import {t} from "./i18n";

// Shared browsers require an online login after inactivity. No credentials are saved here.
export function guardDevice(root:HTMLElement, mount:()=>()=>void) {
  const storage=localStorage;
  const shared=()=>storage.getItem("smartstock:shared")==="1";
  const last="smartstock:lastAction", locked="smartstock:locked";
  const idle=()=>Date.now()-Number(storage.getItem(last))>=300000;
  let unmount:(()=>void)|undefined;
  let locking=false;
  async function lock(){
    if(locking) return;
    locking=true;
    storage.setItem(locked,"1");
    sessionStorage.removeItem("smartstock:active");
    storage.removeItem("smartstock:company");
    unmount?.();
    root.replaceChildren();
    const panel=document.createElement("section");
    panel.className="panel";
    const retry=document.createElement("button");
    retry.textContent=t("retry");
    retry.className="action";
    panel.append(t("offlineLocked")+" ",retry);
    root.append(panel);
    async function endSession(){
      if(retry.disabled) return;
      retry.disabled=true;
      try{
        await api.logout();
        storage.removeItem(locked);
        storage.removeItem("smartstock:shared");
        location.replace(location.pathname);
      }catch{retry.disabled=false;}
    }
    retry.onclick=endSession;
    window.addEventListener("online",endSession);
    await endSession();
  }
  const check=()=>{if(storage.getItem(locked) || (shared() && (idle() || !sessionStorage.getItem("smartstock:active")))) void lock();};
  check();
  if(locking) return;
  unmount=mount();
  window.addEventListener("storage",e=>{if(e.key===locked && e.newValue==="1") void lock();});
  for(const event of ["pageshow","focus"]) window.addEventListener(event,check);
  setInterval(check,10000);
  for(const event of ["pointerdown","keydown","touchstart"]) window.addEventListener(event,()=>{
    check();
    if(shared() && !locking) storage.setItem(last,String(Date.now()));
  },true);
}
