// DeepSeek 官方能力：实时模型列表与账户余额（由后端代理，前端不接触 API Key）。
import { API_BASE } from './client'

export interface DeepSeekModel {
  id: string
  name: string
  owned_by: string
  context_window: number
  max_output_tokens: number
  input_modalities: string[]
  output_modalities: string[]
  /** 模型支持的 reasoning_effort 档位，按接口建议顺序返回。 */
  effort_levels: string[]
  default_effort: string
}

export interface DeepSeekModelsResponse {
  models: DeepSeekModel[]
  fetched_at: string
}

export interface BalanceInfo {
  currency: string
  total_balance: string
  granted_balance: string
  topped_up_balance: string
}

export interface DeepSeekBalance {
  is_available: boolean
  balance_infos: BalanceInfo[]
  fetched_at: string
}

async function readError(res: Response): Promise<string> {
  const data = (await res.json().catch(() => ({}))) as { detail?: string }
  return data.detail || `HTTP ${res.status}`
}

/** 拉取模型列表；force=true 时忽略后端缓存。 */
export async function fetchDeepSeekModels(force = false): Promise<DeepSeekModelsResponse> {
  const query = force ? '?force=true' : ''
  const res = await fetch(`${API_BASE}/deepseek/models${query}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(12000),
  })
  if (!res.ok) throw new Error(await readError(res))
  return (await res.json()) as DeepSeekModelsResponse
}

/** 查询账户余额；force=true 时忽略后端 30 秒缓存。 */
export async function fetchDeepSeekBalance(force = false): Promise<DeepSeekBalance> {
  const query = force ? '?force=true' : ''
  const res = await fetch(`${API_BASE}/deepseek/balance${query}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(12000),
  })
  if (!res.ok) throw new Error(await readError(res))
  return (await res.json()) as DeepSeekBalance
}
