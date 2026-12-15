<script setup lang="ts">
import { ref, watch } from "vue";
import { CalendarDays } from "@lucide/vue";
import { displayDate, locale, t } from "./i18n";

defineOptions({ inheritAttrs: false });
const props = defineProps<{ type: "date" | "datetime-local"; min?: string; required?: boolean }>();
const model = defineModel<string>({ required: true });
const picker = ref<HTMLInputElement>();
const field = ref<HTMLInputElement>();
const draft = ref("");
let editing = false;

function validate() {
  const iso = draft.value.replace(/^(\d{2})\/(\d{2})\/(\d{4})/, "$3-$2-$1").replace(" ", "T");
  const native = picker.value!;
  const format = props.type === "date" ? /^\d{2}\/\d{2}\/\d{4}$/ : /^\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}$/;
  native.value = format.test(draft.value) ? iso : "";
  const valid = native.value !== "" && native.validity.valid;
  field.value!.setCustomValidity(!valid && draft.value ? t("invalidDate") : "");
  editing = model.value !== (valid ? native.value : "");
  model.value = valid ? native.value : "";
}
watch([model, locale], () => {
  if (!editing || model.value) {
    draft.value = displayDate(model.value).replace("T", " ");
    field.value?.setCustomValidity("");
  }
  editing = false;
}, { immediate: true });
watch(() => props.min, () => {
  if (picker.value && draft.value) validate();
}, { flush: "post" });
</script>

<template>
  <input v-if="locale !== 'ar'" v-bind="$attrs" v-model="model" :type="type" :min="min" :required="required">
  <span v-else class="relative block" dir="ltr">
    <input ref="field" v-bind="$attrs" v-model="draft" type="text" dir="ltr" :required="required"
      :placeholder="type === 'date' ? 'DD/MM/YYYY' : 'DD/MM/YYYY HH:mm'" style="padding-right:2.75rem" @input="validate">
    <input ref="picker" :type="type" :min="min" :value="model" tabindex="-1" aria-hidden="true"
      class="pointer-events-none absolute bottom-0 right-0 h-px w-px opacity-0" @change="model = picker!.value">
    <button type="button" class="absolute inset-y-0 right-0 px-3" :aria-label="t('openCalendar')"
      @click="picker?.showPicker()"><CalendarDays :size="18" /></button>
  </span>
</template>
