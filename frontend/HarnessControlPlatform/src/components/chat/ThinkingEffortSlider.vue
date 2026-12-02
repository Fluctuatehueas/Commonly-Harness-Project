<script setup lang="ts">
// Codex 风格的思考强度滑轨：四档吸附、拖动/点击/键盘均可调节。
import { computed, ref } from 'vue'
import type { ThinkingEffort } from '@/api/settings'

const props = withDefaults(
  defineProps<{
    modelValue: ThinkingEffort
    disabled?: boolean
  }>(),
  { disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [value: ThinkingEffort] }>()

const LEVELS: ThinkingEffort[] = ['none', 'low', 'high', 'max']
const LABELS: Record<ThinkingEffort, string> = {
  none: '关',
  low: '低',
  high: '高',
  max: '最高',
}

const trackEl = ref<HTMLDivElement | null>(null)
const dragging = ref(false)

const index = computed(() => Math.max(LEVELS.indexOf(props.modelValue), 0))
const ratio = computed(() => index.value / (LEVELS.length - 1))
const currentLabel = computed(() => LABELS[props.modelValue] || '高')

/** 指针位置换算成最近的档位；拖动时实时吸附，松手即定格。 */
function commitFromPointer(event: PointerEvent) {
  const el = trackEl.value
  if (!el || props.disabled) return
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0) return
  const ratio = Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1)
  const next = LEVELS[Math.round(ratio * (LEVELS.length - 1))]
  if (next && next !== props.modelValue) emit('update:modelValue', next)
}

function onPointerDown(event: PointerEvent) {
  if (props.disabled) return
  event.preventDefault()
  dragging.value = true
  trackEl.value?.focus()
  trackEl.value?.setPointerCapture?.(event.pointerId)
  commitFromPointer(event)
}

function onPointerMove(event: PointerEvent) {
  if (!dragging.value) return
  commitFromPointer(event)
}

function onPointerUp(event: PointerEvent) {
  if (!dragging.value) return
  dragging.value = false
  trackEl.value?.releasePointerCapture?.(event.pointerId)
}

function step(delta: number) {
  if (props.disabled) return
  const next = LEVELS[Math.min(Math.max(index.value + delta, 0), LEVELS.length - 1)]
  if (next && next !== props.modelValue) emit('update:modelValue', next)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowLeft' || event.key === 'ArrowDown') {
    event.preventDefault()
    step(-1)
  } else if (event.key === 'ArrowRight' || event.key === 'ArrowUp') {
    event.preventDefault()
    step(1)
  } else if (event.key === 'Home') {
    event.preventDefault()
    if (props.modelValue !== 'none') emit('update:modelValue', 'none')
  } else if (event.key === 'End') {
    event.preventDefault()
    if (props.modelValue !== 'max') emit('update:modelValue', 'max')
  }
}
</script>

<template>
  <div
    class="effort"
    :class="{ off: modelValue === 'none', disabled, dragging }"
    :title="`思考强度：${currentLabel}（拖动、点击或左右键调节）`"
  >
    <span class="effort-icon" aria-hidden="true">
      <svg viewBox="0 0 16 16" width="11" height="11">
        <path
          d="M8 1.6a4.4 4.4 0 0 0-2.7 7.9v1.3c0 .5.4.9.9.9h3.6c.5 0 .9-.4.9-.9V9.5A4.4 4.4 0 0 0 8 1.6Z"
          fill="none"
          stroke="currentColor"
          stroke-width="1.1"
          stroke-linejoin="round"
        />
        <path d="M6.3 13.4h3.4M6.8 15h2.4" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" />
      </svg>
    </span>
    <span class="effort-value">{{ currentLabel }}</span>
    <div
      ref="trackEl"
      class="effort-track"
      role="slider"
      tabindex="0"
      :aria-valuemin="0"
      :aria-valuemax="LEVELS.length - 1"
      :aria-valuenow="index"
      :aria-valuetext="currentLabel"
      :aria-disabled="disabled"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
      @keydown="onKeydown"
    >
      <span class="effort-rail" aria-hidden="true"></span>
      <span class="effort-fill" :style="{ width: `${ratio * 100}%` }" aria-hidden="true"></span>
      <span
        v-for="(level, i) in LEVELS"
        :key="level"
        class="effort-tick"
        :class="{ active: i <= index }"
        :style="{ left: `${(i / (LEVELS.length - 1)) * 100}%` }"
        aria-hidden="true"
      ></span>
      <span class="effort-thumb" :style="{ left: `${ratio * 100}%` }" aria-hidden="true"></span>
    </div>
  </div>
</template>

<style scoped>
.effort {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px 0 8px;
  color: var(--text-2);
  border: 1px solid rgba(126, 154, 198, 0.22);
  border-radius: 999px;
  background: rgba(10, 16, 30, 0.35);
  transition: border-color 0.18s ease, background 0.18s ease, box-shadow 0.18s ease;
}

.effort:hover:not(.disabled) {
  border-color: rgba(55, 208, 196, 0.42);
  background: rgba(55, 208, 196, 0.07);
  box-shadow: 0 0 14px rgba(55, 208, 196, 0.12);
}

.effort.disabled {
  opacity: 0.5;
  pointer-events: none;
}

.effort.off {
  color: var(--text-3);
}

.effort-icon {
  display: inline-flex;
  color: currentColor;
}

.effort-value {
  min-width: 22px;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.02em;
  text-align: center;
  color: currentColor;
}

.effort-track {
  position: relative;
  width: 74px;
  height: 18px;
  cursor: pointer;
  outline: none;
  touch-action: none;
  user-select: none;
}

.effort-track:focus-visible {
  border-radius: 999px;
  box-shadow: 0 0 0 2px rgba(55, 208, 196, 0.45);
}

.effort-rail,
.effort-fill {
  position: absolute;
  top: 50%;
  left: 0;
  height: 3px;
  border-radius: 999px;
  transform: translateY(-50%);
}

.effort-rail {
  width: 100%;
  background: rgba(126, 154, 198, 0.24);
}

.effort-fill {
  background: linear-gradient(90deg, #37d0c4, #5b8cff 58%, #b07cff);
  transition: width 0.24s cubic-bezier(0.2, 0.8, 0.2, 1);
}

.effort.dragging .effort-fill {
  transition: width 0.08s linear;
}

.effort-tick {
  position: absolute;
  top: 50%;
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: rgba(147, 165, 196, 0.55);
  transform: translate(-50%, -50%);
  transition: background 0.18s ease, box-shadow 0.18s ease;
}

.effort-tick.active {
  background: rgba(55, 208, 196, 0.95);
}

.effort-thumb {
  position: absolute;
  top: 50%;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: #eafffb;
  border: 1px solid rgba(55, 208, 196, 0.85);
  box-shadow:
    0 0 0 2px rgba(8, 14, 26, 0.9),
    0 0 10px rgba(55, 208, 196, 0.6);
  transform: translate(-50%, -50%);
  transition: left 0.24s cubic-bezier(0.2, 0.8, 0.2, 1), box-shadow 0.18s ease;
}

.effort.dragging .effort-thumb {
  transition: left 0.08s linear, box-shadow 0.18s ease;
  box-shadow:
    0 0 0 2px rgba(8, 14, 26, 0.9),
    0 0 16px rgba(55, 208, 196, 0.9);
}

.effort.off .effort-thumb {
  background: #b9c6dc;
  border-color: rgba(147, 165, 196, 0.7);
  box-shadow: 0 0 0 2px rgba(8, 14, 26, 0.9);
}
</style>
