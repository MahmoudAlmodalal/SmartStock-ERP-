import { guardDevice } from "./device";
import { createApp } from "vue";
import App from "./App.vue";
import CustomerPortal from "./CustomerPortal.vue";
import { initLocale } from "./i18n";
import { initTheme } from "./theme";
import "./style.css";
import "./workspace.css";
import "./enhancements.css";

initLocale();
initTheme();
const root = document.getElementById("app")!;
const portal = root.hasAttribute("data-customer-portal") || /^\/smartstock-portal\/?$/.test(location.pathname)
  || (import.meta.env.DEV && location.hash === "#/customer-portal");
guardDevice(root,()=>{
  const app=createApp(portal ? CustomerPortal : App);
  app.mount(root);
  return ()=>app.unmount();
});

if (!portal && "serviceWorker" in navigator) {
  navigator.serviceWorker.register(import.meta.env.BASE_URL+"staff-worker.js", {scope:"/smartstock/"})
    .catch(()=>console.warn("SmartStock offline startup unavailable"));
}
