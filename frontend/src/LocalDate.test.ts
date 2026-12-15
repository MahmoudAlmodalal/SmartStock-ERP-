import { createApp, h, nextTick, ref } from "vue";
import { afterEach, describe, expect, it } from "vitest";
import LocalDate from "./LocalDate.vue";
import { applyLocale } from "./i18n";

function mount(type: "date" | "datetime-local", initial: string) {
  applyLocale("ar");
  const value = ref(initial);
  const min = ref("");
  const root = document.createElement("div");
  const app = createApp(() => h(LocalDate, {
    type, min: min.value, modelValue: value.value,
    "onUpdate:modelValue": (iso: string) => { value.value = iso; },
  }));
  app.mount(root);
  const field = root.querySelector<HTMLInputElement>('input[type="text"]')!;
  const calendar = root.querySelector<HTMLInputElement>(`input[type="${type}"]`)!;
  const fill = async (text: string) => {
    field.value = text;
    field.dispatchEvent(new Event("input"));
    await nextTick();
  };
  return { app, field, calendar, fill, value, min };
}

describe("Arabic dates", () => {
  afterEach(() => applyLocale("de"));

  it("keeps partial text, validates calendar dates and rechecks a changed minimum", async () => {
    const { app, field, calendar, fill, value, min } = mount("date", "2024-02-29");
    expect(field.value).toBe("29/02/2024");
    await fill("29/02/");
    expect(field.value).toBe("29/02/");
    expect(value.value).toBe("");
    await fill("29/02/2025");
    expect(field.checkValidity()).toBe(false);
    await fill("28/02/2025");
    expect(value.value).toBe("2025-02-28");
    min.value = "2025-03-01";
    await nextTick();
    expect(field.checkValidity()).toBe(false);
    expect(value.value).toBe("");
    calendar.value = "2025-03-02";
    calendar.dispatchEvent(new Event("change"));
    await nextTick();
    expect(field.value).toBe("02/03/2025");
    expect(field.checkValidity()).toBe(true);
    app.unmount();
  });

  it("round trips local manufacturing times without timezone conversion", async () => {
    const { app, field, fill, value } = mount("datetime-local", "2026-12-01T00:15");
    expect(field.value).toBe("01/12/2026 00:15");
    await fill("31/12/2026 23:45");
    expect(value.value).toBe("2026-12-31T23:45");
    app.unmount();
  });
});
