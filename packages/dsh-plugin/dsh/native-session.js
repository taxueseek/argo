import { randomUUID } from 'node:crypto'
import { mkdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'

const WORKSPACE_TITLE = 'Argo Research'
const MAX_EVIDENCE_CHARS = 10000
const MAX_ANSWER_CHARS = 3500

function getHostService(ctx, name) {
  if (!ctx || typeof ctx !== 'object') return undefined
  if (typeof ctx.get === 'function') {
    try {
      const svc = ctx.get(name)
      if (svc !== undefined) return svc
    } catch { /* fall through to direct property */ }
  }
  return ctx[name]
}

export function getNativeSessionCapabilities(ctx) {
  const sessionController = getHostService(ctx, 'sessionController')
  const workspaceRegistry = getHostService(ctx, 'workspaceRegistry')
  return {
    available: Boolean(sessionController && typeof sessionController.create === 'function'),
    canPrompt: Boolean(sessionController && typeof sessionController.prompt === 'function'),
    hasWorkspaceRegistry: Boolean(workspaceRegistry && typeof workspaceRegistry.create === 'function'),
  }
}

/**
 * 宿主 API 鉴权门禁：
 * - DSH 0.3+ 在路由声明 `auth: 'required'` 后会预鉴权并传入 `peer`；
 * - 旧版 DSH 未传 `peer` 时，若存在 `connection.admit`，走宿主原生连接鉴权。
 * 返回 `{ allowed: true }` 或 `{ allowed: false, statusCode }`。
 */
export function admitHostApiRequest(ctx, req, peer) {
  if (peer) return { allowed: true }
  const connection = getHostService(ctx, 'connection')
  if (connection && typeof connection.admit === 'function') {
    const admission = connection.admit(req)
    if (admission && typeof admission === 'object' && 'rejection' in admission) {
      return { allowed: false, statusCode: Number(admission.rejection) || 401 }
    }
  }
  return { allowed: true }
}

/**
 * 把 Argo 工作台已核验的检索证据与初答打包成结构化首轮上下文，
 * 供 DSH 原生会话无缝接力，避免丢出处或上下文超长。
 */
export function buildEvidenceSessionPrompt({ query, modeLabel = '', answer = '', cards = [], question = '' }) {
  const cleanQuery = String(query || '').trim()
  if (!cleanQuery) throw new Error('missing_query')
  const cleanAnswer = String(answer || '').trim().slice(0, MAX_ANSWER_CHARS)
  const cleanQuestion = String(question || '').trim()
  const validCards = Array.isArray(cards) ? cards.filter(c => c && typeof c === 'object') : []

  const lines = [
    `[Argo 工作台证据接力${modeLabel ? ` · ${modeLabel}` : ''}]`,
    `原始问题：${cleanQuery}`,
  ]
  if (cleanAnswer) {
    lines.push('', '工作台初答摘要：', cleanAnswer)
  }
  if (validCards.length > 0) {
    lines.push('', '已检索来源账本（请沿用 [编号] 引用；若需核验或补采请直接调用 argo_fetch / argo_search 等工具）：')
    let budget = MAX_EVIDENCE_CHARS
    for (let i = 0; i < validCards.length; i++) {
      const c = validCards[i]
      const idx = c.index ?? (i + 1)
      const verifiedTag = c.verified ? ' [已核验原文]' : ''
      const snippet = String(c.verifiedText || c.snippet || '').replace(/\s+/g, ' ').trim().slice(0, 320)
      const entry = `[${idx}] ${c.title || '(无标题)'}${verifiedTag}\nURL: ${c.url || ''}\n来源: ${c.source || ''}${c.domain ? ` (${c.domain})` : ''}\n摘录: ${snippet}`
      if (entry.length > budget) break
      budget -= entry.length + 2
      lines.push(entry)
    }
  }
  if (cleanQuestion) {
    lines.push('', `用户追问：${cleanQuestion}`)
  } else {
    lines.push('', '请基于以上已核验来源账本，给出更深入的核验、拆解或下一步可执行建议；如需更多一手资料可直接调用工具补采。')
  }
  return lines.join('\n')
}

export function createNativeSessionManager(ctx, config = {}) {
  let cachedWorkspace = null
  let workspacePromise = null

  function resolveWorkspacePath() {
    const customDir = typeof config?.reportDir === 'string' && config.reportDir.trim()
      ? config.reportDir.trim()
      : ''
    if (customDir) return resolve(customDir)
    const dshHome = process.env.DSH_HOME || join(homedir(), '.dsh')
    return resolve(dshHome, 'argo-research', 'workspace')
  }

  async function ensureWorkspace() {
    const registry = getHostService(ctx, 'workspaceRegistry')
    if (!registry || typeof registry.create !== 'function') return null
    if (workspacePromise) return workspacePromise
    if (cachedWorkspace && typeof registry.get === 'function' && registry.get(cachedWorkspace.id) === cachedWorkspace) {
      return cachedWorkspace
    }
    cachedWorkspace = null
    workspacePromise = (async () => {
      const workPath = resolveWorkspacePath()
      mkdirSync(workPath, { recursive: true })
      const workspace = await registry.create(workPath, WORKSPACE_TITLE)
      if (workspace && workspace.title !== WORKSPACE_TITLE && typeof workspace.setTitle === 'function') {
        await workspace.setTitle(WORKSPACE_TITLE)
      }
      cachedWorkspace = workspace
      return workspace
    })().finally(() => { workspacePromise = null })
    return workspacePromise
  }

  async function bindSessionToWorkspace(sessionId, workspace) {
    if (!workspace || typeof workspace.attachSession !== 'function') return workspace
    const list = Array.isArray(workspace.sessionIds) ? workspace.sessionIds : []
    if (!list.includes(sessionId)) {
      await workspace.attachSession(sessionId)
    }
    return workspace
  }

  async function createSession(payload = {}) {
    const sessionController = getHostService(ctx, 'sessionController')
    if (!sessionController || typeof sessionController.create !== 'function') {
      throw Object.assign(new Error('宿主未提供 sessionController，无法创建原生会话'), { code: 'NATIVE_SESSION_UNAVAILABLE' })
    }
    const query = String(payload.query || '').trim()
    if (!query) {
      throw Object.assign(new Error('missing_query'), { code: 'MISSING_QUERY' })
    }

    let workspace = await ensureWorkspace()
    const createOpts = workspace?.id ? { workspaceId: workspace.id, agentPreset: 'standard' } : { agentPreset: 'standard' }
    let created
    try {
      created = await sessionController.create(createOpts)
    } catch (error) {
      if (workspace && error?.code === 'workspace/not-found') {
        cachedWorkspace = null
        workspace = await ensureWorkspace()
        created = await sessionController.create(workspace?.id ? { workspaceId: workspace.id, agentPreset: 'standard' } : { agentPreset: 'standard' })
      } else {
        throw error
      }
    }

    const sessionId = created?.sessionId
    if (!sessionId) {
      throw new Error('宿主创建原生会话未返回有效 sessionId')
    }
    if (workspace) {
      await bindSessionToWorkspace(sessionId, workspace)
    }
    if (typeof sessionController.rename === 'function') {
      const title = `[Argo] ${query.slice(0, 48)}`
      await sessionController.rename({ sessionId, title }).catch(() => {})
    }

    let prompted = false
    if (payload.autoPrompt !== false && typeof sessionController.prompt === 'function') {
      const text = buildEvidenceSessionPrompt({
        query,
        modeLabel: payload.modeLabel || '',
        answer: payload.answer || '',
        cards: payload.cards || [],
        question: payload.question || '',
      })
      const ac = new AbortController()
      const receipt = await sessionController.prompt({
        sessionId,
        requestId: randomUUID(),
        mode: 'queue',
        content: [{ type: 'text', text }],
        clientTimeZone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai',
      }, ac.signal)
      if (receipt?.accepted === false) {
        throw new Error('宿主会话拒绝接收首轮证据上下文')
      }
      prompted = true
    }

    return {
      ok: true,
      sessionId,
      workspaceId: workspace?.id || null,
      title: `[Argo] ${query.slice(0, 48)}`,
      prompted,
    }
  }

  return {
    capabilities: () => getNativeSessionCapabilities(ctx),
    createSession,
  }
}
