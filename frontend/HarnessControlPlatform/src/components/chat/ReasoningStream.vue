<script setup lang="ts">
// 实时思考流：Claude 风格的单行标题 + 弱化正文，不做整块边框卡片。
import { computed, nextTick, ref, watch } from 'vue'

const props = defineProps<{ text: string; active?: boolean }>()

const expanded = ref(true)
const bodyRef = ref<HTMLElement | null>(null)

/** 收起时的一行摘要：取最后一行有效思考，避免长文本撑开头部。 */
const snippet = computed(() => {
  const lines = String(props.text || '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const last = lines[lines.length - 1] || ''
  return last.length > 80 ? `${last.slice(0, 80)}…` : last
})

function scrollBottom() {
  const element = bodyRef.value
  if (element) element.scrollTop = element.scrollHeight
}

watch(
  () => props.text,
  () => void nextTick(scrollBottom),
  { immediate: true },
)

// 每次进入新的思考阶段自动展开，用户手动收起后保持收起。
watch(
  () => props.active,
  (value) => {
    if (value) expanded.value = true
  },
)
</script>

<template>
  <div class="reasoning-stream">
    <button
      class="rs-head"
      type="button"
      :title="expanded ? '收起思考内容' : '展开思考内容'"
      @click="expanded = !expanded"
    >
      <span class="rs-chev" :class="{ open: expanded }">›</span>
      <span class="rs-label" :class="{ live: props.active }">
        {{ props.active ? '思考中' : '思考过程' }}
      </span>
      <span v-if="!expanded && snippet" class="rs-snippet">{{ snippet }}</span>
    </button>
    <div v-if="expanded" ref="bodyRef" class="rs-body">
      {{ props.text || '…' }}<span v-if="props.active" class="rs-cursor">▍</span>
    </div>
  </div>
</template>

<style scoped>
.reasoning-stream {
  padding: 1px 0 4px 2px;
  min-width: 0;
}
.rs-head {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 2px 4px 2px 0;
  border: 0;
  background: none;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.5;
  cursor: pointer;
  text-align: left;
}
.rs-head:hover .rs-label {
  color: var(--text-2);
}
.rs-chev {
  display: inline-block;
  color: var(--text-3);
  transform: rotate(0deg);
  transition: transform 0.15s ease;
}
.rs-chev.open {
  transform: rotate(90deg);
}
.rs-label {
  flex-shrink: 0;
  letter-spacing: 0.02em;
  transition: color 0.15s ease;
}
/* 思考中的微光：只做透明度呼吸，不引入彩色块 */
.rs-label.live {
  color: var(--accent-cyan);
  animation: rs-pulse 1.6s ease-in-out infinite;
}
@keyframes rs-pulse {
  0%,
  100% {
    opacity: 0.55;
  }
  50% {
    opacity: 1;
  }
}
.rs-snippet {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-3);
  opacity: 0.75;
}
.rs-body {
  margin: 2px 0 0 13px;
  max-height: 220px;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-3);
}
.rs-cursor {
  margin-left: 1px;
  color: var(--text-3);
  animation: rs-cursor 0.9s steps(1) infinite;
}
@keyframes rs-cursor {
  50% {
    opacity: 0;
  }
}
</style>
