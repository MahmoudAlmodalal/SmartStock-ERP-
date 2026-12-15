<script setup lang="ts">
defineProps<{ tab: string }>();
</script>

<template>
  <!-- Each cached panel retains its own slot and child component state. -->
  <div class="space-y-6">
    <slot :name="tab" />
  </div>
</template>
