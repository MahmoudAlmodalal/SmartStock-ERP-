import { createApp } from "vue";
import App from "./App.vue";
import { initLocale } from "./i18n";
import { initTheme } from "./theme";
import "./style.css";

initLocale();
initTheme();
createApp(App).mount("#app");
