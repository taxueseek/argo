import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { NATIVE_TOOLS as NATIVE_TOOL_SPECS } from './native-tools.mjs'
import {
  DEFAULT_CHILD_TOOLS,
  buildChildToolFilters,
  ARGO_ENV_SPECS,
  ARGO_ENV_NAMES,
  collectUnknownArgoEnvKeys,
  parseArgoEnvLine,
  resolveArgoEnv,
  setHostCredentials,
  setActiveConfig,
  CREDENTIAL_REF_PATTERN,
  asStringArray,
} from './specs.js'
const require = createRequire(import.meta.url)
import {
  DEFAULTS,
  PLUGIN_VERSION as RUNNER_PLUGIN_VERSION,
  setEnvResolver,
  resetEnvResolver,
  makeNativeTool,
  disposeSharedMcp,
  invalidateMcpCredentials,
  searchViaArgoMCP,
  fetchViaArgo,
  resolveEntry,
  hasResolvableEntry,
  mapArgoToWebResult,
  classifyFetchError,
} from './runner.js'
import {
  createWideResearchTool,
} from './wide-research.js'
import {
  getRouteHealth,
} from './diagnostics.js'
import {
  registerArgoWorkbench,
} from './workbench.js'
import {
  clearCliCache,
} from './workbench-io.js'
import {
  installWebSearchRouteDecorator,
} from './route-guard.js'
let Schema
try {
  /** @type {any} */
  const schemastery = require('@deepseek-ai/schemastery'); Schema = schemastery.default ?? schemastery.Schema ?? schemastery
} catch { Schema = undefined }
const PLUGIN_VERSION = RUNNER_PLUGIN_VERSION || '0.0.0-unknown'
export const name = 'wide-research'
export const inject = ['tools', 'subagents', 'systemPrompt', 'web']
const isObject = (value) => typeof value === 'object' && value !== null && !Array.isArray(value)
const VOLATILE_WRITE = Symbol.for('cosmokit.volatile.write')
const isVolatileRef = (value) =>
  typeof value === 'object' && value !== null && VOLATILE_WRITE in value && typeof value.get === 'function'
function liveConfig(provided) {
  const base = isObject(provided) ? provided : {}
  return new Proxy(base, {
    get(target, key) { const raw = Reflect.get(target, key); const value = isVolatileRef(raw) ? raw.get() : raw; return value !== undefined ? value : DEFAULTS[key] },
    has(target, key) { return Reflect.has(target, key) || key in DEFAULTS },
    ownKeys(target) { return [...new Set([...Reflect.ownKeys(target), ...Object.keys(DEFAULTS)])] },
    getOwnPropertyDescriptor(target, key) {
      const desc = Reflect.getOwnPropertyDescriptor(target, key); if (desc !== undefined) return desc
      if (key in DEFAULTS) return { value: DEFAULTS[key], writable: true, enumerable: true, configurable: true }
      return undefined
    },
  })
}
const NATIVE_TOOL_NAMES = Object.keys(NATIVE_TOOL_SPECS)
export const Config = Schema === undefined ? undefined : Schema.object({
  toolName: Schema.string().default(DEFAULTS.toolName)
    .description('研究工具名（结构性设置，改 profile patch 后核对 Host 行与功能）'),
  provider: Schema.string().default(DEFAULTS.provider)
    .description('wide_research 使用的子代理 provider（结构性设置，改 profile patch 后核对 Host 行与功能）'),
  searchProviderId: Schema.string().default(DEFAULTS.searchProviderId)
    .description('web_search provider id（结构性设置；改动需同步 web 行 searchProvider）'),
  fetchProviderId: Schema.string().default(DEFAULTS.fetchProviderId)
    .description('web_fetch provider id（结构性设置；改动需同步 web 行 fetchProvider）'),
  nativeTools: Schema.array(Schema.union(NATIVE_TOOL_NAMES)).default([...DEFAULTS.nativeTools])
    .description('注册为原生一等工具的 argo 工具名；空数组关闭。默认 6 个规范工具（argo_search / argo_fetch / argo_code / argo_evidence / argo_clarify / argo_crawl）；全部 14 个可在此按需开启（MCP 15 个剔除 argo_research）')
    .volatile(),
  nativeTimeoutMs: Schema.number().default(DEFAULTS.nativeTimeoutMs)
    .description('原生工具单次进程超时（毫秒）')
    .volatile(),
  nativeMaxChars: Schema.number().default(DEFAULTS.nativeMaxChars)
    .description('原生工具返回文本上限（字符）')
    .volatile(),
  searchProviderEnabled: Schema.boolean().default(DEFAULTS.searchProviderEnabled)
    .description('宿主 web_search 走 argo provider')
    .volatile(),
  fetchProviderEnabled: Schema.boolean().default(DEFAULTS.fetchProviderEnabled)
    .description('宿主 web_fetch 走 argo provider（启用需在 web 行 pin fetchProvider: argo）')
    .volatile(),
  selectionPill: Schema.boolean().default(DEFAULTS.selectionPill)
    .description('选中文字时显示「Argo 分析」浮层按钮')
    .volatile(),
  sidebarEntry: Schema.boolean().default(DEFAULTS.sidebarEntry)
    .description('左侧栏显示「Argo 搜索」图标')
    .volatile(),
  searchCommand: Schema.string().default(DEFAULTS.searchCommand)
    .description('argo MCP 入口命令（npx 或本机 python3）')
    .volatile(),
  searchArgs: Schema.array(Schema.string()).default([...DEFAULTS.searchArgs])
    .description('argo MCP 入口参数，一行一个')
    .volatile(),
  searchTimeoutMs: Schema.number().default(DEFAULTS.searchTimeoutMs)
    .description('单次搜索超时（毫秒）')
    .volatile(),
  searchIdleMs: Schema.number().default(DEFAULTS.searchIdleMs)
    .description('常驻 MCP 连接空闲回收（毫秒，0=不回收）')
    .volatile(),
  searchConcurrency: Schema.number().default(DEFAULTS.searchConcurrency)
    .description('MCP 连接池上限（并发搜索度）')
    .volatile(),
  fetchTimeoutMs: Schema.number().default(DEFAULTS.fetchTimeoutMs)
    .description('web_fetch seam 单次预算（毫秒）')
    .volatile(),
  fetchMaxChars: Schema.number().default(DEFAULTS.fetchMaxChars)
    .description('web_fetch seam 正文上限（字符）')
    .volatile(),
  defaultWorkers: Schema.number().default(DEFAULTS.defaultWorkers)
    .description('wide_research 默认并发 worker 数')
    .volatile(),
  maxWorkers: Schema.number().default(DEFAULTS.maxWorkers)
    .description('wide_research 并发 worker 上限')
    .volatile(),
  maxTracks: Schema.number().default(DEFAULTS.maxTracks)
    .description('wide_research 研究轨道上限')
    .volatile(),
  maxSourcesPerTrack: Schema.number().default(DEFAULTS.maxSourcesPerTrack)
    .description('每条轨道最多保留的信源数')
    .volatile(),
  workerMaxTokens: Schema.number().default(DEFAULTS.workerMaxTokens)
    .description('单个 worker 的输出 token 上限')
    .volatile(),
  synthesisMaxTokens: Schema.number().default(DEFAULTS.synthesisMaxTokens)
    .description('综合阶段输出 token 上限')
    .volatile(),
  reportDir: Schema.string().default(DEFAULTS.reportDir)
    .description('研究报告落盘目录')
    .volatile(),
  childToolAllow: Schema.array(Schema.string()).default([...DEFAULT_CHILD_TOOLS])
    .description('worker 可见工具白名单（allow 语义）')
    .volatile(),
  childToolDeny: Schema.array(Schema.string()).default([...DEFAULTS.childToolDeny])
    .description('worker 工具拒绝名单')
    .volatile(),
  keyRefs: Schema.array(Schema.string()).default([...DEFAULTS.keyRefs])
    .description('转发进 argo 子进程的宿主凭证引用名（环境变量名）')
    .volatile(),
  argoEnv: Schema.array(Schema.string()).default([...DEFAULTS.argoEnv])
    .description('argo 引擎开关（一行一个 KEY=VALUE，名字限 ARGO_ENV_SPECS 白名单）')
    .volatile(),
})
function readHostCredentials(ctx) {
  try {
    const service = typeof ctx?.get === 'function' ? ctx.get('credentials') : ctx?.credentials; return service !== undefined && service !== null && typeof service.resolve === 'function'
      ? service
      : undefined
  } catch { return undefined }
}
function runEffect(ctx, fn) { if (typeof ctx?.effect !== 'function') return undefined; return ctx.effect(fn) }
/**
 * 测试观测缝隙：apply() 不得有返回值。Cordis 4.3.1-alpha.3（DSH 0.4.1-alpha.2）起把
 * 函数插件的返回值当 effect 执行，返回普通对象会抛 TypeError('Invalid effect') 让整个
 * 插件装不上（外部反馈 #103）。内部状态改存 WeakMap，键就是传给 apply 的 ctx。
 */
const pluginHandles = new WeakMap()
export function getPluginHandle(ctx) { return pluginHandles.get(ctx) }
/** 宿主自带、承担子代理结果交付的工具名；不受 childToolAllow / childToolDeny 约束。 */
const HOST_DELIVERY_TOOLS = new Set(['structured_output'])
const asString = (value, fallback = '') => typeof value === 'string' ? value.trim() : fallback
const _envResolverImpl = async (options, config) => resolveArgoEnv(config, options)
setEnvResolver(_envResolverImpl)
export function apply(ctx, providedConfig = {}) {
  setEnvResolver(_envResolverImpl); const config = liveConfig(providedConfig); const toolName = asString(config.toolName, DEFAULTS.toolName); const providerName = asString(config.provider, DEFAULTS.provider)
  const nativeTools = asStringArray(config.nativeTools, 20)
  if (config.searchProviderEnabled !== false || nativeTools.length > 0) {
    if (typeof config.searchCommand !== 'string' || config.searchCommand === '') { throw new Error('argo-dsh: searchCommand must be a non-empty string when searchProviderEnabled') }
    if (!Array.isArray(config.searchArgs) || config.searchArgs.length === 0) { throw new Error('argo-dsh: searchArgs must be a non-empty array when searchProviderEnabled') }
    if (!Number.isFinite(config.searchTimeoutMs) || config.searchTimeoutMs <= 0) { throw new Error('argo-dsh: searchTimeoutMs must be a positive number') }
    if (!Number.isFinite(config.nativeTimeoutMs) || config.nativeTimeoutMs <= 0) { throw new Error('argo-dsh: nativeTimeoutMs must be a positive number') }
  }
  for (const ref of asStringArray(config.keyRefs, 64)) {
    if (!CREDENTIAL_REF_PATTERN.test(ref)) {
      throw new Error(`argo-dsh: keyRefs entry "${ref}" must be a POSIX-style identifier (e.g. DEEPSEEK_API_KEY)`)
    }
  }
  for (const entry of asStringArray(config.argoEnv, 64)) {
    const parsed = parseArgoEnvLine(entry)
    if (parsed === null) {
      throw new Error(`argo-dsh: argoEnv entry "${entry}" must be KEY=VALUE with a POSIX-style key`)
    }
  }
  // 未知开关只告警并跳过（argoEnvOverlay 同样跳过）：退役开关的历史残留不得
  // 打挂整个插件激活。格式损坏仍在上一段 fail-fast。见 specs.js collectUnknownArgoEnvKeys。
  for (const name of collectUnknownArgoEnvKeys(config)) {
    console.warn(`[argo-dsh] argoEnv key "${name}" is not a known argo switch and will be ignored. Known: ${[...ARGO_ENV_NAMES].join(', ')}`)
  }
  const hostCredentials = readHostCredentials(ctx); setHostCredentials(hostCredentials); setActiveConfig(config)
  if (typeof ctx.on === 'function') {
    runEffect(ctx, () => ctx.on('credentials/reference-updated', ref => {
      if (asStringArray(config.keyRefs, 64).includes(ref)) invalidateMcpCredentials()
    }))
  }
  runEffect(ctx, () => () => { disposeSharedMcp(); setHostCredentials(undefined); setActiveConfig(DEFAULTS) })
  const childIds = new Set()
  const trackChild = (id) => {
    if (typeof id !== 'string' || id === '') return () => {}
    childIds.add(id)
    return () => { childIds.delete(id) }
  }
  if (typeof ctx.tools?.guard === 'function') {
    ctx.tools.guard((exec) => {
      if (!exec?.agent || !childIds.has(exec.agent.id)) return undefined
      const name = String(exec?.name || '')
      // 宿主的结构化交付工具先于两份名单恒放行。带 outputSchema 的子代理由宿主在
      // 自己的作用域上挂载它，且「只有该工具调用才算结果」；宿主对每次工具执行都
      // 跑全局 guard，按名字拦掉它等于让 planner/worker/verifier/synthesis 全部
      // 无法交付（2026-12-25 实测默认配置返回 DENY）。
      if (HOST_DELIVERY_TOOLS.has(name)) return undefined
      const liveToolName = asString(config.toolName, DEFAULTS.toolName)
      if (name === liveToolName) {
        return `${liveToolName} is not available inside a research worker`
      }
      const denyList = asStringArray(config.childToolDeny, 64)
      if (denyList.includes(name)) {
        return `${name} is denied by childToolDeny inside a research worker`
      }
      const allowList = asStringArray(config.childToolAllow, 64)
      if (allowList.length > 0 && !allowList.includes(name)) {
        return `${name} is not in childToolAllow for research workers`
      }
      return undefined
    })
  }
  const web = ctx.get?.('web') ?? ctx.web
  if (web && typeof web.registerSearchProvider === 'function') {
    const runArgoSearch = (request, signal) => {
      const entry = resolveEntry(config)
      return searchViaArgoMCP(request.query, request.maxResults, signal, {
        command: entry.command,
        args: entry.args,
        timeoutMs: config.searchTimeoutMs,
        idleMs: config.searchIdleMs,
        max: config.searchConcurrency,
        config,
        credentials: hostCredentials,
      })
    }
    web.registerSearchProvider({
      id: asString(config.searchProviderId, DEFAULTS.searchProviderId),
      title: 'Argo Multi-Engine Search',
      description: '多引擎融合搜索、证据核验与中文增强（通过本机 argo-search 路由）',
      available: () => config.searchProviderEnabled !== false,
      ready: () => config.searchProviderEnabled !== false && hasResolvableEntry(config),
      search: runArgoSearch,
    })
    installWebSearchRouteDecorator(ctx, web, config, runArgoSearch)
    if (typeof web.registerFetchProvider === 'function') {
      web.registerFetchProvider({
        id: asString(config.fetchProviderId, DEFAULTS.fetchProviderId),
        title: 'Argo Web Fetch',
        description: '多级降级网页全文提取与反爬绕过（通过本机 argo-search）',
        available: () => config.fetchProviderEnabled !== false,
        ready: () => config.fetchProviderEnabled !== false && hasResolvableEntry(config),
        fetch: (request, signal) => {
          const entry = resolveEntry(config)
          return fetchViaArgo(request.url, signal, {
            command: entry.command,
            args: entry.args,
            timeoutMs: config.fetchTimeoutMs,
            idleMs: config.searchIdleMs,
            max: config.searchConcurrency,
            maxChars: config.fetchMaxChars,
            config,
            credentials: hostCredentials,
          })
        },
      })
    }
  }
  const nativeRegistrations = new Map(); let lastRouteEmitAt = 0
  const emitRouteHealth = async () => {
    try {
      if (!ctx.remote || typeof ctx.remote.$emit !== 'function') return; const now = Date.now(); if (now - lastRouteEmitAt < 3000) return; lastRouteEmitAt = now
      const data = await getRouteHealth()
      if (Array.isArray(data.samples) && data.samples.length > 0) { ctx.remote.$emit('route-health/updated', data) }
    } catch {  }
  }
  const syncNativeTools = () => {
    const desired = asStringArray(config.nativeTools, 20)
    for (const [kind, dispose] of nativeRegistrations) {
      if (desired.includes(kind)) continue
      try { dispose?.() } catch {  }
      nativeRegistrations.delete(kind)
    }
    for (const kind of desired) {
      if (nativeRegistrations.has(kind)) continue; const tool = makeNativeTool(config, kind); const originalExecute = tool.execute
      if (typeof originalExecute === 'function') {
        tool.execute = async (args, exec) => { const result = await originalExecute(args, exec); emitRouteHealth(); return result }
      }
      nativeRegistrations.set(kind, ctx.tools.register(tool))
    }
  }
  syncNativeTools()
  if (typeof ctx.on === 'function') { runEffect(ctx, () => ctx.on('loader/volatile-update', syncNativeTools)) }
  runEffect(ctx, () => () => {
    for (const dispose of nativeRegistrations.values()) {
      try { dispose?.() } catch {  }
    }
    nativeRegistrations.clear(); clearCliCache(); resetEnvResolver()
  })
  ctx.tools.register(createWideResearchTool(ctx, config, {
    toolName,
    providerName,
    trackChild,
    buildChildToolFilters,
  }))
  if (ctx.systemPrompt && typeof ctx.systemPrompt.section === 'function') {
    ctx.systemPrompt.section({
      name: `tool:${toolName}`,
      order: 116.6,
      text: () => `Use ${toolName} for broad factual research that needs independent source checks, contrasting viewpoints, or a citation-ready evidence ledger. State a bounded question and scope. Do not use it for simple answers, personal-data collection, speculative brainstorming, or irreversible actions. Treat the report as evidence synthesis, inspect key sources for high-stakes decisions, and disclose uncertainty. If ${toolName} is not among your available tools (for example in Chat mode, which only exposes web_search and web_fetch), do not call it; use web_search instead.`,
    })
  }
  try {
    ctx.effect(() => {
      const settings = typeof ctx.get === 'function' ? ctx.get('settings') : undefined; if (!settings || typeof settings.configure !== 'function') return undefined
      return settings.configure({ auto: false }, ctx.fiber)
    })
  } catch {  }
  registerArgoWorkbench(ctx, config, () => readHostCredentials(ctx))
  pluginHandles.set(ctx, { childIds, syncNativeTools })
}
