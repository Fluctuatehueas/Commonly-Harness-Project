<script setup lang="ts">
// 录音状态条：波形 + 状态文案，放在输入框内部，交互心智对齐 ChatGPT。
import VoiceWave from './VoiceWave.vue'

const props = withDefaults(
  defineProps<{
    state?: 'recording' | 'transcribing'
  }>(),
  { state: 'recording' },
)
</script>

<template>
  <div class="voice-bar" :class="props.state">
    <VoiceWave :active="props.state === 'recording'" :bars="28" />
    <span class="voice-status">
      {{ props.state === 'recording' ? '正在聆听…' : '正在转写…' }}
    </span>
    <span class="voice-hint">
      {{ props.state === 'recording' ? '点击右侧停止' : '请稍候' }}
    </span>
  </div>
</template>

<style scoped>
.voice-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  padding: 6px 10px;
  border: 1px solid rgba(236, 241, 247, 0.12);
  border-radius: 10px;
  background: rgba(236, 241, 247, 0.05);
  animation: voice-bar-in 0.18s ease-out;
}

.voice-bar.transcribing {
  opacity: 0.8;
}

.voice-status {
  font-size: 12px;
  color: var(--text-2);
  white-space: nowrap;
}

.voice-hint {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--text-3);
  white-space: nowrap;
}

@keyframes voice-bar-in {
  from {
    opacity: 0;
    transform: translateY(2px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
