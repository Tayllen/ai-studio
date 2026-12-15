<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{ html: string; image?: string; title: string; width: number; fit: boolean }>()
const viewport = ref<HTMLElement>()
const available = ref(0)
const height = computed(() => props.width === 390 ? 844 : props.width === 768 ? 1024 : 800)
const scale = computed(() => props.fit ? Math.min(1, available.value / props.width) : 1)
let observer: ResizeObserver | undefined

onMounted(() => {
  const el = viewport.value
  if (!el) return
  available.value = el.clientWidth
  observer = new ResizeObserver(() => { available.value = el.clientWidth })
  observer.observe(el)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <figure>
    <figcaption>{{ width }} × {{ height }} <span>{{ Math.round(scale * 100) }}%</span></figcaption>
    <div ref="viewport" class="viewport">
      <div class="paper" :style="{ width: `${width * scale}px`, height: `${height * scale}px` }">
        <img v-if="image" :src="image" :alt="title" :width="width" :height="height"
          :style="{ transform: `scale(${scale})` }" />
        <iframe v-else
          :title="title" sandbox="" referrerpolicy="no-referrer" :srcdoc="html"
          :width="width" :height="height" :style="{ transform: `scale(${scale})` }"
        />
      </div>
    </div>
  </figure>
</template>

<style scoped>
figure {
  margin: 0; min-width: 0; padding: 9px 14px 16px;
  background: radial-gradient(#29364b 0.8px, transparent 0.9px) 0 0 / 15px 15px, #0a111e;
  border: 1px solid #27374f; border-radius: 10px;
}
figcaption {
  display: flex; justify-content: space-between; align-items: center;
  font: 11px/1.6 'Cascadia Code', Consolas, monospace; color: #adc1da; margin-bottom: 9px;
}
figcaption span { color: #8cbcff; }
.viewport { min-width: 0; overflow: auto; max-height: max(440px, 74vh); scrollbar-color: #445b7c #101926; }
.paper { position: relative; margin-inline: auto; overflow: hidden; background: white; border-radius: 5px; }
img { object-fit: contain; object-position: center top; }
iframe, img { display: block; position: absolute; inset: 0 auto auto 0; max-width: none; border: none; transform-origin: 0 0; color-scheme: light; }
@media (max-width: 600px) { figure { padding: 7px; } }
</style>
