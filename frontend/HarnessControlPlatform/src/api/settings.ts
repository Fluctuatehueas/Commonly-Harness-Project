// 后端运行参数：思考模式 / 思考强度 / 联网搜索 / 沙箱配置，写入 .env 后热更新
import { API_BASE } from './client'

/** DeepSeek reasoning_effort 四档；none 等价于关闭思考。 */
export type ThinkingEffort = 'none' | 'low' | 'high' | 'max'

export interface ModelSettings {
  model_name: string
  base_url: string
  has_api_key: boolean
  thinking_enabled: boolean
  thinking_effort?: ThinkingEffort
  web_search_enabled: boolean
  quick_options_enabled: boolean
}

export type ModelSettingsPatch = Partial<
  Pick<
    ModelSettings,
    'thinking_enabled' | 'thinking_effort' | 'web_search_enabled' | 'quick_options_enabled'
  >
>

/** 全局 LLM 配置：写在 .env，所有未独立配置的 Agent 共用。 */
export interface GlobalModelSettings {
  model_name: string
  base_url: string
  has_api_key: boolean
  context_limit: number
  env_path: string
}

export interface GlobalModelSettingsPatch {
  model_name?: string
  base_url?: string
  api_key?: string
  context_limit?: number
}

export async function fetchGlobalModelSettings(): Promise<GlobalModelSettings> {
  const res = await fetch(`${API_BASE}/settings/model/global`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(6000),
  })
  if (!res.ok) throw new Error(`读取全局模型失败: HTTP ${res.status}`)
  return (await res.json()) as GlobalModelSettings
}

export async function updateGlobalModelSettings(
  patch: GlobalModelSettingsPatch,
): Promise<GlobalModelSettings> {
  const res = await fetch(`${API_BASE}/settings/model/global`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    current?: GlobalModelSettings
  }
  if (!res.ok) throw new Error(data.detail || `保存全局模型失败: HTTP ${res.status}`)
  if (!data.current) throw new Error('后端未返回最新全局模型配置')
  return data.current
}

/** 消息反馈开关：关闭时前端隐藏赞同/不赞同/重试按钮。 */
export async function fetchFeedbackSettings(): Promise<{ enabled: boolean }> {
  const res = await fetch(`${API_BASE}/settings/feedback`)
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return (await res.json()) as { enabled: boolean }
}

export interface SandboxSettings {
  configured: boolean
  mode: 'sandbox' | 'local'
  host: string
  port: number
  has_api_key: boolean
  image: string
  default_timeout_seconds: number
  sandbox_timeout_seconds: number
  prewarm_enabled: boolean
  use_server_proxy: boolean
  notice: string
}

export interface RuntimeProbe {
  command: string
  label: string
  available: boolean
  path: string
  version: string
  min_version: string
  satisfied: boolean
  download: string
  hint: string
  message?: string
}

export interface LocalEnvironment {
  platform: string
  runnable: number
  items: RuntimeProbe[]
}

export interface StoragePaths {
  user_data_dir: string
  preferred_dir: string
  fallback: boolean
  error: string
  workspace_root: string
  mcp_root: string
  mcp_config: string
  skills_root: string
  plugins_root?: string
  plugin_market_root?: string
}

export interface PluginRootInfo {
  plugins_root: string
  users_root: string
  market_root: string
}

export interface SandboxSettingsResponse {
  sandbox: SandboxSettings
  status: { configured: boolean; mode: 'sandbox' | 'local'; notice: string }
  local_env: LocalEnvironment
  paths: StoragePaths
}

export interface SandboxSettingsPatch {
  host?: string
  port?: number
  api_key?: string
  clear_api_key?: boolean
  image?: string
  default_timeout_seconds?: number
  sandbox_timeout_seconds?: number
  prewarm_enabled?: boolean
  use_server_proxy?: boolean
}

export interface SandboxCheckResult {
  reachable: boolean
  host: string
  port: number
  message: string
}

export interface ContextBudgetInfo {
  window: number
  reserve: number
  usable: number
  soft: number
  hard: number
  keep: number
  soft_pct: number
  hard_pct: number
}

export interface ContextSettings {
  enabled: boolean
  trigger: number
  hard: number
  keep: number
  alert_threshold: number
  min_rounds: number
  cooldown: number
  max_defer: number
  timeout_seconds: number
  eval_enabled: boolean
  eval_judge: boolean
  heartbeat_seconds: number
  budget: ContextBudgetInfo
}

export type ContextSettingsPatch = Partial<Omit<ContextSettings, 'budget'>>

export interface ArchiveSettings {
  /** 超过该天数没有新记录的会话自动归档；0 表示关闭。 */
  days: number
}

export async function fetchArchiveSettings(): Promise<ArchiveSettings> {
  const res = await fetch(`${API_BASE}/settings/archive`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(6000),
  })
  if (!res.ok) throw new Error(`读取归档设置失败: HTTP ${res.status}`)
  return (await res.json()) as ArchiveSettings
}

export async function updateArchiveSettings(
  days: number,
): Promise<ArchiveSettings> {
  const res = await fetch(`${API_BASE}/settings/archive`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ days }),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    current?: ArchiveSettings
  }
  if (!res.ok) throw new Error(data.detail || `保存归档设置失败: HTTP ${res.status}`)
  if (!data.current) throw new Error('后端未返回最新归档设置')
  return data.current
}

export async function fetchContextSettings(): Promise<ContextSettings> {
  const res = await fetch(`${API_BASE}/settings/context`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(6000),
  })
  if (!res.ok) throw new Error(`读取压缩配置失败: HTTP ${res.status}`)
  return (await res.json()) as ContextSettings
}

export async function updateContextSettings(
  patch: ContextSettingsPatch,
): Promise<ContextSettings> {
  const res = await fetch(`${API_BASE}/settings/context`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    current?: ContextSettings
  }
  if (!res.ok) throw new Error(data.detail || `保存压缩配置失败: HTTP ${res.status}`)
  if (!data.current) throw new Error('后端未返回最新压缩配置')
  return data.current
}

export async function fetchModelSettings(): Promise<ModelSettings> {
  const res = await fetch(`${API_BASE}/settings/model`, {
    signal: AbortSignal.timeout(4000),
  })
  if (!res.ok) throw new Error(`读取设置失败: HTTP ${res.status}`)
  return (await res.json()) as ModelSettings
}

export async function updateModelSettings(
  patch: ModelSettingsPatch,
): Promise<ModelSettings> {
  const res = await fetch(`${API_BASE}/settings/model`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    current?: ModelSettings
  }
  if (!res.ok) throw new Error(data.detail || `保存设置失败: HTTP ${res.status}`)
  if (!data.current) throw new Error('后端未返回最新设置')
  return data.current
}

export async function fetchPluginRoot(): Promise<PluginRootInfo> {
  const res = await fetch(`${API_BASE}/settings/storage/plugin-root`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(8000),
  })
  if (!res.ok) throw new Error(`读取插件库位置失败: HTTP ${res.status}`)
  return (await res.json()) as PluginRootInfo
}

export async function updatePluginRoot(
  path: string,
): Promise<PluginRootInfo & { ok: boolean; changed: boolean }> {
  const res = await fetch(`${API_BASE}/settings/storage/plugin-root`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    ok?: boolean
    changed?: boolean
    plugins_root?: string
    users_root?: string
    market_root?: string
  }
  if (!res.ok) {
    throw new Error(
      typeof data.detail === 'string'
        ? data.detail
        : `切换插件库位置失败: HTTP ${res.status}`,
    )
  }
  return {
    ok: Boolean(data.ok),
    changed: Boolean(data.changed),
    plugins_root: String(data.plugins_root || ''),
    users_root: String(data.users_root || ''),
    market_root: String(data.market_root || ''),
  }
}

export async function fetchSandboxSettings(): Promise<SandboxSettingsResponse> {
  const res = await fetch(`${API_BASE}/settings/sandbox`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(15000),
  })
  if (!res.ok) throw new Error(`读取沙箱设置失败: HTTP ${res.status}`)
  return (await res.json()) as SandboxSettingsResponse
}

export async function updateSandboxSettings(
  patch: SandboxSettingsPatch,
): Promise<SandboxSettingsResponse> {
  const res = await fetch(`${API_BASE}/settings/sandbox`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  const data = (await res.json().catch(() => ({}))) as {
    detail?: string
    sandbox?: SandboxSettings
    status?: SandboxSettingsResponse['status']
  }
  if (!res.ok) {
    throw new Error(
      typeof data.detail === 'string' ? data.detail : `保存沙箱设置失败: HTTP ${res.status}`,
    )
  }
  return fetchSandboxSettings()
}

export async function checkSandboxPort(
  host?: string,
  port?: number,
): Promise<SandboxCheckResult> {
  const query = new URLSearchParams()
  if (host) query.set('host', host)
  if (port) query.set('port', String(port))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const res = await fetch(`${API_BASE}/settings/sandbox/check${suffix}`, {
    method: 'POST',
  })
  if (!res.ok) throw new Error(`检测沙箱服务失败: HTTP ${res.status}`)
  return (await res.json()) as SandboxCheckResult
}

export async function fetchSandboxStatus(): Promise<SandboxSettingsResponse['status']> {
  const res = await fetch(`${API_BASE}/settings/sandbox/status`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(5000),
  })
  if (!res.ok) throw new Error(`读取执行模式失败: HTTP ${res.status}`)
  return (await res.json()) as SandboxSettingsResponse['status']
}

/** 首屏自检结果：LLM 缺失阻断，沙箱缺失仅警告。 */
export interface ReadinessReport {
  ready: boolean
  blocking: boolean
  issues: string[]
  llm: {
    configured: boolean
    model_name: string
    base_url: string
  }
  sandbox: {
    configured: boolean
    mode: 'sandbox' | 'local'
    notice: string
  }
  env_path: string
}

export async function fetchReadiness(): Promise<ReadinessReport> {
  const res = await fetch(`${API_BASE}/settings/readiness`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(6000),
  })
  if (!res.ok) throw new Error(`读取运行自检失败: HTTP ${res.status}`)
  return (await res.json()) as ReadinessReport
}

