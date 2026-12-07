import { ref } from "vue";

export type Theme = "system" | "light" | "dark";
export const THEMES: Theme[] = ["system", "light", "dark"];
const KEY = "smartstock:theme";

export const theme = ref<Theme>("system");

export function isDark(choice: Theme, prefersDark: boolean): boolean {
  return choice === "dark" || (choice === "system" && prefersDark);
}

export function applyTheme(next: Theme, doc: Document = document, storage?: Storage, prefersDark = false) {
  theme.value = next;
  doc.documentElement.classList.toggle("dark", isDark(next, prefersDark));
  doc.documentElement.style.colorScheme = isDark(next, prefersDark) ? "dark" : "light";
  storage?.setItem(KEY, next);
}

export function initTheme() {
  const stored = localStorage.getItem(KEY);
  const media = matchMedia("(prefers-color-scheme: dark)");
  const choice = THEMES.includes(stored as Theme) ? (stored as Theme) : "system";
  applyTheme(choice, document, undefined, media.matches);
  media.addEventListener("change", () => applyTheme(theme.value, document, undefined, media.matches));
}
