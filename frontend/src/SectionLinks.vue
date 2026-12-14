<script setup lang="ts">
import { t } from "./i18n";

defineProps<{ sections: string[] }>();
function jump(id: string) {
  const target = document.getElementById(id);
  target?.focus({preventScroll:true});
  target?.scrollIntoView({block:"start"});
}
</script>
<template>
  <nav class="section-links" :aria-label="t('shortcuts')">
    <button v-for="section in sections" :key="section" type="button" @click="jump(section)">{{ t(section) }}</button>
  </nav>
</template>
