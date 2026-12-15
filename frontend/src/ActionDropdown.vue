<script setup lang="ts">
import { nextTick, ref, useId, watch } from "vue";

const props = defineProps<{ label: string; test: string; upperBoundary?: HTMLElement }>();
const id = useId();
const trigger = ref<HTMLButtonElement>();
const panel = ref<HTMLElement>();
const open = ref(false);

function position() {
  const anchor = trigger.value!.getBoundingClientRect();
  const box = panel.value!;
  const end = document.dir === "rtl" ? anchor.left : anchor.right - box.offsetWidth;
  const upperEdge = Math.max(0, props.upperBoundary?.getBoundingClientRect().bottom ?? 0);
  const below = innerHeight - anchor.bottom - 12;
  const above = anchor.top - upperEdge - 12;
  const preferredHeight = props.upperBoundary ? Math.min(100, box.scrollHeight + 2) : 244;
  const flip = below < preferredHeight && above > below;
  box.style.left = Math.max(8, Math.min(end, innerWidth - box.offsetWidth - 8)) + "px";
  box.style.maxHeight = Math.max(0, flip ? above : below) + "px";
  box.style.top = (flip ? anchor.top - box.offsetHeight - 4 : anchor.bottom + 4) + "px";
}
function dismiss(e: Event) {
  if (!trigger.value?.parentElement?.contains(e.target as Node)) open.value = false;
}
watch(open, async (visible, _, cleanup) => {
  if (!visible) return;
  document.addEventListener("pointerdown", dismiss);
  document.addEventListener("focusin", dismiss);
  window.addEventListener("resize", position);
  window.addEventListener("scroll", position, true);
  cleanup(() => {
    document.removeEventListener("pointerdown", dismiss);
    document.removeEventListener("focusin", dismiss);
    window.removeEventListener("resize", position);
    window.removeEventListener("scroll", position, true);
  });
  await nextTick();
  if (!panel.value || !open.value) return;
  if (props.upperBoundary && innerHeight - trigger.value!.getBoundingClientRect().bottom < 112) {
    trigger.value!.scrollIntoView({ block: "center", inline: "nearest" });
  }
  position();
  panel.value.querySelector<HTMLButtonElement>("button:enabled")?.focus({ preventScroll: true });
});
function close() {
  open.value = false;
  trigger.value?.focus({ preventScroll: true });
}
function move(step: number) {
  const items = Array.from(panel.value!.querySelectorAll<HTMLButtonElement>("button:enabled"));
  const index = items.indexOf(document.activeElement as HTMLButtonElement);
  items[(index + step + items.length) % items.length]?.focus();
}
</script>
<template>
  <div class="dropdown" @keydown.esc.stop="close">
    <button ref="trigger" type="button" class="action" :data-test="test" :aria-controls="id"
      :aria-expanded="open" @click="open = !open" @keydown.down.prevent="open = true">
      {{ label }} <span aria-hidden="true">▾</span>
    </button>
    <div v-show="open" :id="id" ref="panel" class="choices" role="group" :aria-label="label"
      @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)"
      @click="($event.target as Element).closest('button') && close()">
      <slot />
    </div>
  </div>
</template>
<style scoped>
.dropdown:not(:has(.choices button)), .choices :deep(section:not(:has(button))) { display:none; }
.choices { position:fixed; z-index:100; width:min(19rem, 100vw - 16px); overflow:auto; padding:.4rem;
  border:1px solid var(--line); border-radius:.75rem; background:var(--surface); box-shadow:0 6px 24px #0002; }
.choices :deep(button) { display:block; width:100%; padding:.6rem; text-align:start; border-radius:.4rem; overflow-wrap:normal; }
.choices :deep(button:hover) { color:var(--accent); background:var(--tint); }
.choices :deep(h4) { padding:.5rem; color:var(--muted); border-top:1px solid var(--line); }
</style>
