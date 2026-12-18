<script setup lang="ts">
import { t } from "./i18n";
withDefaults(defineProps<{ total: number; page: number; pageSize?: number; disabled?: boolean }>(), { pageSize: 100 });
defineEmits<{ change: [page: number] }>();
</script>
<template>
  <div v-if="total > pageSize || page > 1" class="flex flex-wrap items-center gap-3 my-3">
    <button type="button" class="action" :disabled="disabled || page <= 1" @click="$emit('change', page-1)">{{ t("reportPrevious") }}</button>
    <span role="status">{{ page }} / {{ Math.max(1, Math.ceil(total/pageSize)) }} · {{ total }}</span>
    <button type="button" class="action" :disabled="disabled || page * pageSize >= total" @click="$emit('change', page+1)">{{ t("reportNext") }}</button>
  </div>
</template>
