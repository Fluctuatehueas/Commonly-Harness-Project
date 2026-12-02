// 后端运行参数（思考强度 / 联网搜索）：与 /settings/model 双向同步
import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  fetchModelSettings,
  updateModelSettings,
  type ModelSettingsPatch,
  type ThinkingEffort,
} from '@/api/settings'

export const useSettingsStore = defineStore('settings', () => {
  // thinking 保留给旧组件读取；真实控制项是 thinkingEffort（none 即关闭）。
  const thinking = ref(false)
  const thinkingEffort = ref<ThinkingEffort>('high')
  const webSearch = ref(true)
  const quickOptions = ref(true)
  // null=未探测；false=后端不可达（开关只做本地展示，不写后端）
  const online = ref<boolean | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref('')
  // 已确认落库的档位：请求失败时回滚到这里，而不是回滚到乐观值。
  const confirmedEffort = ref<ThinkingEffort>('high')
  let effortTimer: number | null = null

  function apply(data: {
    thinking_enabled?: boolean
    thinking_effort?: ThinkingEffort
    web_search_enabled?: boolean
    quick_options_enabled?: boolean
  }) {
    if (data.thinking_effort) {
      thinkingEffort.value = data.thinking_effort
      confirmedEffort.value = data.thinking_effort
      thinking.value = data.thinking_effort !== 'none'
    } else {
      thinking.value = Boolean(data.thinking_enabled)
      thinkingEffort.value = thinking.value ? 'high' : 'none'
      confirmedEffort.value = thinkingEffort.value
    }
    webSearch.value = Boolean(data.web_search_enabled)
    quickOptions.value = data.quick_options_enabled !== false
  }

  async function load() {
    loading.value = true
    try {
      const data = await fetchModelSettings()
      apply(data)
      online.value = true
      error.value = ''
    } catch {
      online.value = false
    } finally {
      loading.value = false
    }
  }

  async function patch(values: ModelSettingsPatch) {
    // 先落本地值，保证滑块手感即时；失败再回滚。
    const previous = {
      webSearch: webSearch.value,
      quickOptions: quickOptions.value,
    }
    if (values.thinking_effort !== undefined) {
      thinkingEffort.value = values.thinking_effort
      thinking.value = values.thinking_effort !== 'none'
    } else if (values.thinking_enabled !== undefined) {
      thinking.value = values.thinking_enabled
      thinkingEffort.value = values.thinking_enabled ? 'high' : 'none'
    }
    if (values.web_search_enabled !== undefined) webSearch.value = values.web_search_enabled
    if (values.quick_options_enabled !== undefined) {
      quickOptions.value = values.quick_options_enabled
    }
    if (online.value === false) return
    saving.value = true
    try {
      const data = await updateModelSettings(values)
      apply(data)
      online.value = true
      error.value = ''
    } catch (err) {
      // 强度回滚到上一次确认值；其它开关回滚到本次修改前。
      thinkingEffort.value = confirmedEffort.value
      thinking.value = confirmedEffort.value !== 'none'
      webSearch.value = previous.webSearch
      quickOptions.value = previous.quickOptions
      error.value = (err as Error).message
    } finally {
      saving.value = false
    }
  }

  const setThinking = (value: boolean) => patch({ thinking_enabled: value })

  /**
   * 滑轨拖动会连续产生多个档位，先在本地即时生效，再防抖落库，
   * 避免一次拖动打出多条并发 PATCH 产生乱序。
   */
  function setThinkingEffort(value: ThinkingEffort) {
    thinkingEffort.value = value
    thinking.value = value !== 'none'
    if (online.value === false) return
    if (effortTimer !== null) window.clearTimeout(effortTimer)
    effortTimer = window.setTimeout(() => {
      effortTimer = null
      void patch({ thinking_effort: value })
    }, 180)
  }

  const setWebSearch = (value: boolean) => patch({ web_search_enabled: value })
  const setQuickOptions = (value: boolean) => patch({ quick_options_enabled: value })

  return {
    thinking,
    thinkingEffort,
    webSearch,
    quickOptions,
    online,
    loading,
    saving,
    error,
    load,
    setThinking,
    setThinkingEffort,
    setWebSearch,
    setQuickOptions,
  }
})
