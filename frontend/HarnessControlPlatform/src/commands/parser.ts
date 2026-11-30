// 命令解析：把输入框文本拆成「命令 + 正文」。
// 规则：命令只能出现在行首或空白后；每条命令按声明的最多参数个数吞掉参数，
// 参数之后的同一行文本视为正文（例如 `/mcp slack 帮我总结`）。

import type { ParsedCommand, ParsedInput } from '@/types/commands'

/** 每条命令最多吞掉多少个位置参数（不够时按实际数量）。 */
const MAX_ARGS: Record<string, number> = {
  help: 1,
  history: 1,
  rename: 1,
  export: 1,
  think: 1,
  web: 1,
  agent: 2,
  skills: 1,
  mcp: 1,
  plugin: 3,
  taskflow: 1,
  skill: 3,
}

interface Token {
  value: string
  start: number
  end: number
}

function tokenize(text: string): Token[] {
  const tokens: Token[] = []
  let index = 0
  while (index < text.length) {
    if (/\s/.test(text[index]!)) {
      index += 1
      continue
    }
    const start = index
    let value = ''
    if (text[index] === '"') {
      index += 1
      while (index < text.length && text[index] !== '"') {
        if (text[index] === '\\' && index + 1 < text.length) {
          index += 1
        }
        value += text[index]
        index += 1
      }
      if (text[index] === '"') index += 1
      tokens.push({ value, start, end: index })
      continue
    }
    while (index < text.length && !/\s/.test(text[index]!)) {
      value += text[index]
      index += 1
    }
    tokens.push({ value, start, end: index })
  }
  return tokens
}

function isCommandToken(token: Token, text: string, names: Set<string>): boolean {
  if (!token.value.startsWith('/') || token.value.length < 2) return false
  if (token.start > 0 && !/\s/.test(text[token.start - 1]!)) return false
  return names.has(token.value.slice(1).toLowerCase())
}

/**
 * 解析输入文本。
 * - 未知命令且出现在行首时返回 error，不当作正文静默发送。
 * - commands 按出现顺序返回，start/end 用于从正文中剔除。
 */
export function parseInput(
  text: string,
  names: Set<string>,
  chips?: Set<string>,
): ParsedInput {
  const raw = text ?? ''
  if (!raw.trim()) return { commands: [], rest: raw }
  const tokens = tokenize(raw)
  const commands: ParsedCommand[] = []
  const consumed: Array<{ start: number; end: number }> = []

  let index = 0
  while (index < tokens.length) {
    const token = tokens[index]!
    const atStart = token.start === 0 || /\s/.test(raw[token.start - 1]!)
    if (!atStart || !token.value.startsWith('/')) {
      index += 1
      continue
    }
    const name = token.value.slice(1).toLowerCase()
    if (!names.has(name)) {
      // 行首的未知命令直接提示，避免用户以为执行了。
      if (token.start === 0) {
        return {
          commands,
          rest: '',
          error: `未知命令：${token.value}（输入 /help 查看可用命令）`,
        }
      }
      index += 1
      continue
    }

    const maxArgs = MAX_ARGS[name] ?? 0
    const args: string[] = []
    const flags: Record<string, string | boolean> = {}
    let cursor = index + 1
    let end = token.end
    while (cursor < tokens.length && args.length < maxArgs) {
      const next = tokens[cursor]!
      if (next.value.startsWith('/') && isCommandToken(next, raw, names)) break
      if (next.value.startsWith('--')) {
        const body = next.value.slice(2)
        const [key, value] = body.split('=', 2)
        if (key) flags[key] = value ?? true
        end = next.end
        cursor += 1
        continue
      }
      if (next.value.startsWith('-') && next.value !== '-') {
        const key = next.value.replace(/^-+/, '')
        if (key) flags[key] = true
        end = next.end
        cursor += 1
        continue
      }
      args.push(next.value)
      end = next.end
      cursor += 1
    }

    const commandRaw = raw.slice(token.start, end)
    // 只有行首命令或真正的命令芯片才算命令；正文里碰巧出现的 /xxx 不执行。
    const lineStart = raw.lastIndexOf('\n', token.start - 1) + 1
    const atLineStart = !raw.slice(lineStart, token.start).trim()
    if (!atLineStart && chips && !chips.has(commandRaw)) {
      index += 1
      continue
    }

    commands.push({
      raw: commandRaw,
      name,
      args,
      flags,
      start: token.start,
      end,
    })
    consumed.push({ start: token.start, end })
    index = cursor
  }

  let rest = ''
  let cursor = 0
  for (const range of consumed) {
    rest += raw.slice(cursor, range.start)
    cursor = range.end
  }
  rest += raw.slice(cursor)
  rest = rest
    .split('\n')
    .map((line) => line.replace(/^\s+|\s+$/g, ''))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()

  return { commands, rest }
}

/** 用于建议面板的「当前输入段」：命令名或某个命令的参数前缀。 */
export interface CommandContextInfo {
  command: string
  commandTyped: string
  partial: string
  /** 当前命令 token 的起始位置（相对全文），用于精确替换。 */
  tokenStart: number
  /** 替换结束位置（相对全文）；命令阶段覆盖整个 token，参数阶段到光标。 */
  tokenEnd: number
  stage: 'command' | 'argument'
}

function emptyContext(): CommandContextInfo {
  return {
    command: '',
    commandTyped: '',
    partial: '',
    tokenStart: 0,
    tokenEnd: 0,
    stage: 'command',
  }
}

/**
 * 计算光标处的命令上下文。
 *
 * 不再限制「命令必须在行首」：只要当前 token 以 ``/`` 开头且位于词边界
 * （行首或空白后），就进入命令阶段；其后同一行的参数进入参数阶段。
 * 这样芯片可以插在任意位置，普通文本里的 ``/`` 也不会被误判。
 */
export function contextAt(text: string, offset: number): CommandContextInfo {
  const lineStart = text.lastIndexOf('\n', Math.max(0, offset - 1)) + 1
  const lineEnd = text.indexOf('\n', offset)
  const lineLimit = lineEnd === -1 ? text.length : lineEnd
  const tokens = tokenize(text).filter(
    (token) => token.start >= lineStart && token.start < lineLimit,
  )
  if (!tokens.length) return emptyContext()

  const caretIndex = tokens.findIndex(
    (token) => offset > token.start && offset <= token.end,
  )
  const caretToken = caretIndex >= 0 ? tokens[caretIndex] : null

  // 光标在命令 token 内（含末尾）：按命令名补全。
  if (caretToken && caretToken.value.startsWith('/')) {
    const name = caretToken.value.slice(1).toLowerCase()
    return {
      command: name,
      commandTyped: caretToken.value,
      partial: name,
      tokenStart: caretToken.start,
      tokenEnd: caretToken.end,
      stage: 'command',
    }
  }

  // 参数阶段：向前找最近的命令 token，只在同一行内生效。
  let commandIndex = -1
  if (caretToken) {
    for (let index = caretIndex - 1; index >= 0; index -= 1) {
      if (tokens[index]!.value.startsWith('/')) {
        commandIndex = index
        break
      }
    }
  } else {
    for (let index = tokens.length - 1; index >= 0; index -= 1) {
      const token = tokens[index]!
      if (token.end > offset) continue
      if (token.value.startsWith('/')) {
        commandIndex = index
        break
      }
    }
  }
  if (commandIndex < 0) return emptyContext()

  const commandToken = tokens[commandIndex]!
  const partial =
    caretToken && !caretToken.value.startsWith('/')
      ? caretToken.value.slice(0, Math.max(0, offset - caretToken.start))
      : ''
  return {
    command: commandToken.value.slice(1).toLowerCase(),
    commandTyped: commandToken.value,
    partial,
    tokenStart: commandToken.start,
    tokenEnd: offset,
    stage: 'argument',
  }
}
