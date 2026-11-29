// 浏览器 / Electron 端语音采集：16k PCM → 后端 /asr/stream。
// 只负责录音、采样与文本回传；识别与凭据都在后端，前端不接触 DashScope。

import { API_BASE } from '@/api/client'
import { USER_ID } from '@/stores/sessions'

export interface AsrStatus {
  enabled: boolean
  provider: string
  model: string
  sample_rate: number
  max_seconds: number
  notice?: string
}

export interface SpeechCallbacks {
  onPartial: (text: string) => void
  onFinal: (text: string) => void
  onError: (message: string) => void
  onStateChange?: (recording: boolean) => void
}

const WORKLET_SOURCE = `
class PcmCapture extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs[0]
    if (!input || !input[0]) return true
    const channel = input[0]
    const pcm = new Int16Array(channel.length)
    for (let i = 0; i < channel.length; i += 1) {
      const sample = Math.max(-1, Math.min(1, channel[i]))
      pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff
    }
    this.port.postMessage(pcm.buffer, [pcm.buffer])
    return true
  }
}
registerProcessor('harness-pcm-capture', PcmCapture)
`

export async function fetchAsrStatus(): Promise<AsrStatus> {
  const res = await fetch(`${API_BASE}/asr/status`, { cache: 'no-store' })
  if (!res.ok) throw new Error(`语音识别状态读取失败: HTTP ${res.status}`)
  return (await res.json()) as AsrStatus
}

export class SpeechSession {
  private ws: WebSocket | null = null
  private ctx: AudioContext | null = null
  private stream: MediaStream | null = null
  private source: MediaStreamAudioSourceNode | null = null
  private node: AudioWorkletNode | null = null
  private callbacks: SpeechCallbacks | null = null
  private finalText = ''
  private active = false
  private doneWaiter: (() => void) | null = null
  private maxTimer: number | null = null

  get recording(): boolean {
    return this.active
  }

  async start(callbacks: SpeechCallbacks): Promise<void> {
    if (this.active) return
    const status = await fetchAsrStatus()
    if (!status.enabled) {
      throw new Error(status.notice || '语音识别不可用，请检查服务端配置')
    }
    this.callbacks = callbacks

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        sampleRate: 16000,
        echoCancellation: true,
        noiseSuppression: true,
      },
    })
    this.stream = stream

    const wsUrl = `${API_BASE.replace(/^http/, 'ws')}/asr/stream?${asrSocketQuery()}`
    const ws = new WebSocket(wsUrl)
    this.ws = ws
    ws.binaryType = 'arraybuffer'
    await new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(
        () => reject(new Error('连接语音识别服务超时')),
        6000,
      )
      ws.onopen = () => {
        window.clearTimeout(timer)
        resolve()
      }
      ws.onerror = () => {
        window.clearTimeout(timer)
        reject(new Error('无法连接语音识别服务'))
      }
    })

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(String(event.data)) as {
          type?: string
          text?: string
          message?: string
        }
        if (data.type === 'partial') {
          callbacks.onPartial(data.text || '')
        } else if (data.type === 'final') {
          this.finalText = data.text || ''
          callbacks.onFinal(this.finalText)
        } else if (data.type === 'done') {
          if (data.text) {
            this.finalText = data.text
            callbacks.onFinal(this.finalText)
          }
          this.doneWaiter?.()
          this.doneWaiter = null
        } else if (data.type === 'error') {
          callbacks.onError(data.message || '语音识别失败')
        }
      } catch {
        // 非 JSON 帧忽略，避免打断录音。
      }
    }
    ws.onclose = () => {
      this.active = false
      callbacks.onStateChange?.(false)
    }

    const ctx = new AudioContext({ sampleRate: status.sample_rate || 16000 })
    this.ctx = ctx
    if (ctx.state === 'suspended') await ctx.resume()
    const blob = new Blob([WORKLET_SOURCE], { type: 'application/javascript' })
    const url = URL.createObjectURL(blob)
    try {
      await ctx.audioWorklet.addModule(url)
    } finally {
      URL.revokeObjectURL(url)
    }
    const source = ctx.createMediaStreamSource(stream)
    const node = new AudioWorkletNode(ctx, 'harness-pcm-capture')
    this.source = source
    this.node = node
    node.port.onmessage = (event) => {
      if (this.ws?.readyState === WebSocket.OPEN && event.data instanceof ArrayBuffer) {
        this.ws.send(event.data)
      }
    }
    source.connect(node)
    // 不连接 destination：避免把麦克风回放出来。
    this.active = true
    callbacks.onStateChange?.(true)
    const limit = Number(status.max_seconds || 0)
    if (limit > 0) {
      this.maxTimer = window.setTimeout(() => {
        callbacks.onError(`录音已达 ${limit} 秒上限，已自动停止`)
        void this.stop()
      }, limit * 1000)
    }
  }

  /** 停止录音并等待终稿；超时也返回已识别的文本。 */
  async stop(): Promise<string> {
    if (!this.active && !this.ws) return this.finalText
    const ws = this.ws
    if (ws?.readyState === WebSocket.OPEN) {
      const finished = new Promise<void>((resolve) => {
        this.doneWaiter = resolve
        window.setTimeout(resolve, 3500)
      })
      ws.send(JSON.stringify({ type: 'stop' }))
      await finished
    }
    this.cleanup()
    return this.finalText
  }

  /** 取消录音：不等待终稿，直接断开。 */
  cancel(): void {
    const ws = this.ws
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'cancel' }))
    }
    this.cleanup()
  }

  private cleanup(): void {
    this.active = false
    try {
      this.node?.port.close()
      this.node?.disconnect()
      this.source?.disconnect()
    } catch {
      // 忽略断开异常
    }
    this.stream?.getTracks().forEach((track) => track.stop())
    const ctx = this.ctx
    if (ctx && ctx.state !== 'closed') void ctx.close()
    const ws = this.ws
    if (ws && ws.readyState <= WebSocket.OPEN) ws.close()
    this.callbacks?.onStateChange?.(false)
    this.ws = null
    this.ctx = null
    this.stream = null
    this.source = null
    this.node = null
    this.doneWaiter = null
    if (this.maxTimer !== null) {
      window.clearTimeout(this.maxTimer)
      this.maxTimer = null
    }
  }
}

/** 当前用户 ID 透传给后端，便于按用户限流与审计。 */
export function asrSocketQuery(): string {
  return `user_id=${encodeURIComponent(USER_ID)}`
}
