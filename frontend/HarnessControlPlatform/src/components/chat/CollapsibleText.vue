<script setup lang="ts">
// 用户长消息折叠：默认展示前 N 行，点击展开查看全文。
// 折叠状态只存在于组件内部，切换会话或刷新页面后自动回到折叠态。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { parseInput } from '@/commands/parser'

const props = withDefaults(
  defineProps<{
    text: string
    lines?: number
    commandNames?: Set<string>
    /** 真实命令芯片原文；为空数组表示这条消息没有命令，undefined 时兼容旧历史按解析结果渲染。 */
    commandChips?: string[]
  }>(),
  {
    lines: 8,
    commandNames: undefined,
    commandChips: undefined,
  },
)

interface TextSegment {
  type: 'text' | 'command'
  text: string
}

/** 把已知命令 token 拆成芯片片段；未知命令与普通正文保持原样。 */
const segments = computed<TextSegment[]>(() => {
  const text = props.text || ''
  const names = props.commandNames
  if (!names || !names.size || !text.includes('/')) return [{ type: 'text', text }]
  const parsed = parseInput(text, names)
  const allowed = props.commandChips
  const commands = allowed
    ? parsed.commands.filter((command) => allowed.includes(command.raw))
    : parsed.commands
  if (!commands.length) return [{ type: 'text', text }]
  const output: TextSegment[] = []
  let cursor = 0
  for (const command of commands) {
    if (command.start > cursor) {
      output.push({ type: 'text', text: text.slice(cursor, command.start) })
    }
    output.push({ type: 'command', text: command.raw })
    cursor = command.end
  }
  if (cursor < text.length) output.push({ type: 'text', text: text.slice(cursor) })
  return output
})

const expanded = ref(false)
const overflow = ref(false)
const limitPx = ref(0)
const contentEl = ref<HTMLElement | null>(null)
let observer: ResizeObserver | null = null

function measure() {
  const el = contentEl.value
  if (!el) return
  const styles = window.getComputedStyle(el)
  const lineHeight = Number.parseFloat(styles.lineHeight) || 20
  const limit = Math.round(lineHeight * props.lines)
  limitPx.value = limit
  // max-height + overflow:hidden 不会改变 scrollHeight，因此可在折叠态下稳定测量。
  overflow.value = el.scrollHeight > limit + 2
}

onMounted(async () => {
  await nextTick()
  measure()
  if (typeof ResizeObserver !== 'undefined' && contentEl.value) {
    observer = new ResizeObserver(() => measure())
    observer.observe(contentEl.value)
  }
})

onBeforeUnmount(() => observer?.disconnect())

watch(
  () => props.text,
  () => void nextTick(measure),
)
</script>

<template>
  <div class="ct">
    <div
      ref="contentEl"
      class="ct-body"
      :class="{ clamped: overflow && !expanded }"
      :style="overflow && !expanded ? { maxHeight: `${limitPx}px` } : undefined"
    >
      <template v-for="(segment, index) in segments" :key="index">
        <span v-if="segment.type === 'command'" class="cmd-chip">{{ segment.text }}</span>
        <template v-else>{{ segment.text }}</template>
      </template>
    </div>
    <button
      v-if="overflow"
      class="ct-toggle"
      type="button"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      {{ expanded ? '收起' : '展开' }}
    </button>
  </div>
</template>

<style scoped>
.ct {
  display: block;
  min-width: 0;
}

.ct-body {
  white-space: pre-wrap;
  word-break: break-word;
}

.ct-body .cmd-chip {
  display: inline-flex;
  align-items: center;
  height: 22px;
  margin: 0 2px;
  padding: 0 8px;
  border-radius: 6px;
  border: 1px solid rgba(91, 140, 255, 0.45);
  background: rgba(91, 140, 255, 0.14);
  color: var(--accent);
  font-family: var(--font-mono);
  font-size: 12px;
  white-space: nowrap;
  vertical-align: middle;
  user-select: text;
}

/* 折叠时底部渐隐，提示还有内容未展示 */
.ct-body.clamped {
  overflow: hidden;
  -webkit-mask-image: linear-gradient(180deg, #000 86%, transparent 100%);
  mask-image: linear-gradient(180deg, #000 86%, transparent 100%);
}

.ct-toggle {
  display: inline-block;
  margin-top: 3px;
  padding: 0;
  font-family: inherit;
  font-size: 11px;
  line-height: 1.5;
  color: var(--text-3);
  white-space: nowrap;
  border: 0;
  background: none;
  cursor: pointer;
  transition: color 0.15s;
}

.ct-toggle:hover {
  color: var(--accent-cyan);
}
</style>
