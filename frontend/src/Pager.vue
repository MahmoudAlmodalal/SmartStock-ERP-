<script setup lang="ts">
import { t } from "./i18n";
defineProps<{ total: number; page: number }>();
defineEmits<{ change: [page: number] }>();
</script>
<template>
  <div v-if="total > 100 || page > 1" class="flex flex-wrap items-center gap-3 my-3">
    <button type="button" class="action" :disabled="page <= 1" @click="$emit('change', page-1)">{{ t("reportPrevious") }}</button>
    <span role="status">{{ page }} / {{ Math.max(1, Math.ceil(total/100)) }} · {{ total }}</span>
    <button type="button" class="action" :disabled="page * 100 >= total" @click="$emit('change', page+1)">{{ t("reportNext") }}</button>
  </div>
</template>
