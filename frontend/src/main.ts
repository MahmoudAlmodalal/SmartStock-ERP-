import { createApp } from "vue";
import App from "./App.vue";
import CustomerPortal from "./CustomerPortal.vue";
import { initLocale } from "./i18n";
import { initTheme } from "./theme";
import "./style.css";

initLocale();
initTheme();
const root = document.getElementById("app")!;
const portal = root.hasAttribute("data-customer-portal") || /^\/smartstock-portal\/?$/.test(location.pathname)
  || (import.meta.env.DEV && location.hash === "#/customer-portal");
createApp(portal ? CustomerPortal : App).mount(root);
