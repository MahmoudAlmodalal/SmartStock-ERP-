<script setup lang="ts">
import { MessageCircle } from "@lucide/vue";
import { ref } from "vue";
import { t } from "./i18n";
import { internationalPhone, whatsappUrl, type Summary } from "./whatsapp";

const props = defineProps<{ phone?: string | null; summary?: Summary; disabled?: boolean }>();
const invalid = ref(false);
function share() {
  const summary = props.summary;
  if (!summary || props.disabled) return;
  invalid.value = false;
  let phone = internationalPhone(props.phone ?? "");
  if (!phone) {
    const entered = window.prompt(t("sharePhone"), props.phone ?? "");
    if (entered === null) return;
    phone = internationalPhone(entered);
    if (!phone) { invalid.value = true; return; }
  }
  window.open(whatsappUrl(phone, summary), "_blank", "noopener,noreferrer");
}
</script>
<template>
  <button type="button" data-test="whatsapp-share" @click="share"
    :disabled="disabled || !summary?.reference || !summary.currency || !summary.total || !Number.isFinite(Number(summary.total))"
    class="inline-flex items-center gap-2 rounded-lg bg-green-700 px-3 py-2 text-sm font-semibold text-white hover:bg-green-800 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-green-800 dark:hover:bg-green-700">
    <MessageCircle :size="17" aria-hidden="true" />{{ t("shareWhatsApp") }}
    <span v-if="invalid" role="alert">{{ t("sharePhone") }}</span>
  </button>
</template>
