<script setup lang="ts">
// 语音输入波形：中性白灰柱状，风格对齐 ChatGPT 的录音条。
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    active?: boolean
    bars?: number
  }>(),
  { active: true, bars: 26 },
)

// 固定伪随机高度：每次渲染一致，避免波形跳动过于杂乱。
const heights = computed(() =>
  Array.from({ length: props.bars }, (_, index) => {
    const wave = Math.abs(Math.sin(index * 1.7 + 0.6))
    return 0.28 + wave * 0.72
  }),
)
</script>

<template>
  <span
    class="voice-wave"
    :class="{ active: props.active }"
    role="img"
    aria-label="录音波形"
  >
    <i
      v-for="(height, index) in heights"
      :key="index"
      :style="{
        height: `${Math.round(height * 100)}%`,
        animationDelay: `${index * 42}ms`,
        animationDuration: `${760 + (index % 5) * 90}ms`,
      }"
    />
  </span>
</template>

<style scoped>
.voice-wave {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  height: 22px;
  min-width: 68px;
}

.voice-wave i {
  width: 2.5px;
  min-height: 3px;
  border-radius: 999px;
  background: rgba(236, 241, 247, 0.9);
  transform-origin: center;
  opacity: 0.45;
  transform: scaleY(0.32);
}

.voice-wave.active i {
  animation-name: voice-bar-pulse;
  animation-timing-function: ease-in-out;
  animation-iteration-count: infinite;
}

@keyframes voice-bar-pulse {
  0%,
  100% {
    transform: scaleY(0.32);
    opacity: 0.4;
  }
  50% {
    transform: scaleY(1);
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .voice-wave.active i {
    animation: none;
    opacity: 0.75;
  }
}
</style>
