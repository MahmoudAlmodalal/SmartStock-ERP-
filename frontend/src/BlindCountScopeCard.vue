<script setup lang="ts">
import type { BlindCountScope } from "./api";
import { t } from "./i18n";

defineProps<{ scope: BlindCountScope }>();
</script>

<template>
  <dl class="grid grid-cols-1 gap-2 rounded border border-slate-300 p-3 text-sm sm:grid-cols-3 dark:border-slate-700" aria-live="polite">
    <div class="min-w-0">
      <dt class="font-semibold">{{ t("warehouse") }}</dt>
      <dd class="break-words" data-test="blind-count-scope-warehouse"><bdi>{{ scope.warehouse_name }}</bdi></dd>
    </div>
    <div class="min-w-0">
      <dt class="font-semibold">{{ t("colShelf") }}</dt>
      <dd class="break-words" data-test="blind-count-scope-shelf">
        <bdi class="code break-all">{{ scope.location_code }}</bdi><template v-if="scope.location_label"> · <bdi>{{ scope.location_label }}</bdi></template>
      </dd>
    </div>
    <div class="min-w-0">
      <dt class="font-semibold">{{ t("colSku") }}</dt>
      <dd class="break-words" data-test="blind-count-scope-sku"><bdi class="code break-all">{{ scope.sku }}</bdi></dd>
    </div>
  </dl>
</template>
