// custom-sources.js — DSH 插件侧自定义搜索源管理与宿主 MCP 只读发现。
//
// 复用 Argo 唯一自适配内核（scripts/engine_probe_adapt.py）与用户级真源
// （~/.config/argo/engines/*.yaml）：
//   - 列出 / 试跑适配 / 保存 / 删除自定义 HTTP、curl、MCP 搜索源；
//   - 只读扫描 DSH profile 的 cordis*.yml，发现已挂载的其他外部 MCP Server
//     （排除 argo 自身，密钥只暴露键名不透传明文），支持一键试跑导入 Argo。

import { execFile } from 'node:child_process'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = resolve(__dirname, '..', '..', '..')
const DEFAULT_PROBE_SCRIPT = join(REPO_ROOT, 'scripts', 'engine_probe_adapt.py')

export function resolvePythonBin(env = process.env) {
  if (env.ARGO_PYTHON && existsSync(env.ARGO_PYTHON)) return env.ARGO_PYTHON
  const venvPy = join(REPO_ROOT, '.venv', 'bin', 'python')
  if (existsSync(venvPy)) return venvPy
  return 'python3'
}

export function resolveProbeScript(env = process.env) {
  if (env.ARGO_PROBE_SCRIPT && existsSync(env.ARGO_PROBE_SCRIPT)) {
    return env.ARGO_PROBE_SCRIPT
  }
  if (existsSync(DEFAULT_PROBE_SCRIPT)) return DEFAULT_PROBE_SCRIPT
  if (env.ARGO_HOME) {
    const candidate = join(env.ARGO_HOME, 'scripts', 'engine_probe_adapt.py')
    if (existsSync(candidate)) return candidate
  }
  throw new Error(`未找到 engine_probe_adapt.py（检查路径：${DEFAULT_PROBE_SCRIPT}）`)
}

export function runProbeAdapt(args, { timeoutMs = 25000, env = process.env } = {}) {
  const pythonBin = resolvePythonBin(env)
  const scriptPath = resolveProbeScript(env)
  return new Promise((resolvePromise, reject) => {
    execFile(
      pythonBin,
      [scriptPath, ...args],
      { timeout: timeoutMs, maxBuffer: 2 * 1024 * 1024, env },
      (err, stdout, stderr) => {
        const text = String(stdout || '').trim()
        if (text) {
          try {
            const parsed = JSON.parse(text)
            resolvePromise(parsed)
            return
          } catch {
            // 若非 JSON 再按错误处理
          }
        }
        if (err) {
          const detail = String(stderr || err.message || err).trim().slice(0, 400)
          reject(new Error(`engine_probe_adapt 执行失败: ${detail}`))
          return
        }
        reject(new Error(`engine_probe_adapt 返回非 JSON 输出: ${text.slice(0, 200)}`))
      },
    )
  })
}

export async function listCustomSources({ env = process.env } = {}) {
  return runProbeAdapt(['list'], { timeoutMs: 8000, env })
}

export async function deleteCustomSource(engineId, { env = process.env } = {}) {
  const id = String(engineId || '').trim()
  if (!id) throw new Error('缺少 engineId')
  return runProbeAdapt(['delete', '--id', id], { timeoutMs: 8000, env })
}

export async function probeAndAdaptSource(payload, { env = process.env } = {}) {
  if (!payload || typeof payload !== 'object') {
    throw new Error('请求体必须是 JSON 对象')
  }
  const kind = String(payload.kind || '').trim().toLowerCase()
  const args = []
  if (kind === 'mcp') {
    const transport = String(payload.transport || (payload.command ? 'stdio' : 'http')).trim().toLowerCase()
    args.push('probe-mcp', '--transport', transport)
    if (transport === 'http') {
      const url = String(payload.url || '').trim()
      if (!url) throw new Error('MCP http 模式必须提供 url')
      args.push('--url', url)
    } else if (transport === 'stdio') {
      const cmd = Array.isArray(payload.command)
        ? payload.command.map((s) => String(s)).filter(Boolean)
        : []
      if (cmd.length === 0) throw new Error('MCP stdio 模式必须提供非空 command 数组')
      args.push('--command', ...cmd)
    } else {
      throw new Error(`不支持的 MCP transport: ${transport}`)
    }
    if (payload.tool) args.push('--tool', String(payload.tool).trim())
  } else if (kind === 'http') {
    args.push('probe-http')
    const curl = String(payload.curl || '').trim()
    const url = String(payload.url || '').trim()
    if (!curl && !url) throw new Error('HTTP 模式必须提供 url 或 curl')
    if (curl) args.push('--curl', curl)
    if (url) args.push('--url', url)
    if (payload.method) args.push('--method', String(payload.method).trim().toUpperCase())
  } else {
    throw new Error(`不支持的源类型 kind: ${kind || '(空)'}（仅支持 mcp 或 http）`)
  }

  if (payload.headers && typeof payload.headers === 'object') {
    for (const [k, v] of Object.entries(payload.headers)) {
      if (k && typeof v === 'string') args.push('--header', `${k}: ${v}`)
    }
  }
  if (payload.engineId) args.push('--id', String(payload.engineId).trim())
  if (payload.canary) args.push('--canary', String(payload.canary).trim())
  if (payload.timeout) args.push('--timeout', String(Number(payload.timeout) || 20))
  if (payload.save) args.push('--save')
  if (payload.overwrite) args.push('--overwrite')

  return runProbeAdapt(args, { timeoutMs: 30000, env })
}

// ── 只读发现 DSH profile 中已配置的其他外部 MCP Server ────────────────────────

function stripQuotes(raw) {
  const s = String(raw || '').trim()
  if ((s.startsWith("'") && s.endsWith("'")) || (s.startsWith('"') && s.endsWith('"'))) {
    return s.slice(1, -1)
  }
  return s
}

/**
 * 轻量解析 cordis*.yml 中 `@deepseek-ai/dsh-mcp-client` 条目（零第三方依赖）。
 * 只提取 serverName / transport / url / command / args 与 env 键名，绝不返回明文密钥。
 */
export function parseMcpEntriesFromCordisYaml(yamlText, sourceFile = '') {
  const lines = String(yamlText || '').split(/\r?\n/)
  const blocks = []
  let current = null

  for (const line of lines) {
    if (/^\s*#/.test(line)) continue
    const itemStart = line.match(/^(\s*)-\s+([A-Za-z0-9_]+)\s*:\s*(.*)$/)
    if (itemStart && itemStart[1].length <= 2) {
      if (current) blocks.push(current)
      current = [line]
    } else if (current) {
      current.push(line)
    }
  }
  if (current) blocks.push(current)

  const results = []
  for (const block of blocks) {
    const joined = block.join('\n')
    if (!joined.includes('dsh-mcp-client')) continue

    const entry = {
      id: '',
      serverName: '',
      transport: 'stdio',
      url: '',
      command: '',
      args: [],
      envKeys: [],
      sourceFile,
    }
    let section = ''
    for (const rawLine of block) {
      if (/^\s*#/.test(rawLine) || !rawLine.trim()) continue
      const indent = rawLine.match(/^(\s*)/)[1].length
      const kv = rawLine.match(/^\s*-?\s*([A-Za-z0-9_-]+)\s*:\s*(.*)$/)
      if (kv) {
        const key = kv[1]
        const val = stripQuotes(kv[2])
        if (key === 'args' && !val) { section = 'args'; continue }
        if (key === 'env' && !val) { section = 'env'; continue }
        if (section === 'env' && indent >= 6) {
          entry.envKeys.push(key)
          continue
        }
        section = ''
        if (key === 'id' && !entry.id) entry.id = val
        else if (key === 'serverName') entry.serverName = val
        else if (key === 'transport') entry.transport = val.toLowerCase() || 'stdio'
        else if (key === 'url') entry.url = val
        else if (key === 'command') entry.command = val
      } else if (section === 'args') {
        const arrItem = rawLine.match(/^\s*-\s+(.+)$/)
        if (arrItem) entry.args.push(stripQuotes(arrItem[1]))
      }
    }

    const name = entry.serverName || entry.id
    if (!name || name.toLowerCase() === 'argo') continue
    if (entry.transport === 'http' && !entry.url) continue
    if (entry.transport === 'stdio' && !entry.command) continue

    results.push({
      id: entry.id || name,
      serverName: name,
      transport: entry.transport,
      url: entry.url,
      command: entry.command ? [entry.command, ...entry.args] : [],
      envKeys: entry.envKeys,
      sourceFile,
    })
  }
  return results
}

export function discoverHostMcpServers({ profileFiles, env = process.env, existingUserIds = [] } = {}) {
  const files = Array.isArray(profileFiles) ? [...profileFiles] : []
  if (files.length === 0) {
    const dshHome = env.DSH_HOME || join(homedir(), '.dsh')
    const profilesRoot = join(dshHome, 'profiles')
    if (existsSync(profilesRoot)) {
      for (const name of readdirSync(profilesRoot)) {
        for (const fname of ['cordis.patch.yml', 'cordis.yml']) {
          const candidate = join(profilesRoot, name, fname)
          if (existsSync(candidate)) files.push(candidate)
        }
      }
    }
  }

  const existingSet = new Set(existingUserIds.map((s) => String(s).toLowerCase()))
  const seen = new Set()
  const discovered = []
  for (const file of files) {
    if (!existsSync(file)) continue
    let text = ''
    try {
      text = readFileSync(file, 'utf8')
    } catch {
      continue
    }
    for (const item of parseMcpEntriesFromCordisYaml(text, file)) {
      const dedupKey = `${item.serverName}|${item.transport}|${item.url || item.command.join(' ')}`
      if (seen.has(dedupKey)) continue
      seen.add(dedupKey)
      const suggestedId = `${item.serverName.toLowerCase().replace(/[^a-z0-9_-]+/g, '_')}_mcp`
      discovered.push({
        ...item,
        suggestedEngineId: suggestedId,
        imported: existingSet.has(suggestedId) || existingSet.has(item.serverName.toLowerCase()),
      })
    }
  }
  return discovered
}
