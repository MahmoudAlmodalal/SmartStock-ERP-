import { createApp } from "vue";
import App from "./App.vue";
import { initLocale } from "./i18n";
import "./style.css";

initLocale();
createApp(App).mount("#app");
