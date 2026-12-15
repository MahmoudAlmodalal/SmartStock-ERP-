<script setup lang="ts">
defineProps<{ address: string }>();
// Prefer breaks after @ and subdomains, keeping the final domain and suffix together.
const wrapPoint = /(?<=@)|(?<=\.)(?=[^.]+\.)/;
</script>

<template>
  <bdi dir="ltr"><template v-for="(part, index) in address.split(wrapPoint)" :key="index"><wbr v-if="index">{{ part }}</template></bdi>
</template>
