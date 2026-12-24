import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Readable } from 'node:stream'
import {
  admitHostApiRequest,
  buildEvidenceSessionPrompt,
  createNativeSessionManager,
  getNativeSessionCapabilities,
} from '../dsh/native-session.js'
import { createWorkbenchHandler } from '../dsh/workbench.js'

function mockReq(method, url, bodyObj = null, headers = {}) {
  const req = bodyObj !== null ? Readable.from([Buffer.from(JSON.stringify(bodyObj))]) : new EventEmitter()
  req.method = method
  req.url = url
  req.headers = { host: '127.0.0.1:8080', ...headers }
  return req
}

function mockRes() {
  const headers = {}
  let chunks = ''
  return {
    statusCode: 200,
    writableEnded: false,
    destroyed: false,
    headersSent: false,
    setHeader(k, v) { headers[k.toLowerCase()] = v },
    end(data = '') { chunks += String(data); this.writableEnded = true },
    json() { return JSON.parse(chunks || '{}') },
    text() { return chunks },
    headers,
  }
}

test('admitHostApiRequest: accepts DSH 0.3 peer and enforces legacy connection.admit rejection', () => {
  const ctxWithReject = { connection: { admit: () => ({ rejection: 401 }) } }
  assert.deepEqual(admitHostApiRequest(ctxWithReject, {}, { id: 'peer-1' }), { allowed: true })
  assert.deepEqual(admitHostApiRequest(ctxWithReject, {}, undefined), { allowed: false, statusCode: 401 })

  const ctxAllow = { connection: { admit: () => ({ ok: true }) } }
  assert.deepEqual(admitHostApiRequest(ctxAllow, {}, undefined), { allowed: true })
})

test('buildEvidenceSessionPrompt: packages verified citations and rejects empty query', () => {
  assert.throws(() => buildEvidenceSessionPrompt({ query: '   ' }), /missing_query/)
  const text = buildEvidenceSessionPrompt({
    query: 'DSH 插件架构对比',
    modeLabel: '深度研究',
    answer: '核心结论见 [1]。',
    cards: [{ index: 1, title: '架构文档', url: 'https://example.com/arch', source: 'web', domain: 'example.com', verified: true, verifiedText: '原生会话复用宿主能力' }],
    question: '继续拆解性能收益',
  })
  assert.match(text, /DSH 插件架构对比/)
  assert.match(text, /\[1\] 架构文档 \[已核验原文\]/)
  assert.match(text, /用户追问：继续拆解性能收益/)
})

test('createNativeSessionManager: creates workspace once, binds session, renames, prompts, and recovers from workspace/not-found', async () => {
  const tmpDir = mkdtempSync(join(tmpdir(), 'argo-native-session-'))
  try {
    let wsCreates = 0
    let sessionSeq = 0
    const attached = []
    const renamed = []
    const prompts = []
    let activeWorkspace = null

    const workspaceRegistry = {
      get: (id) => (activeWorkspace && activeWorkspace.id === id ? activeWorkspace : undefined),
      create: async (path, title) => {
        wsCreates += 1
        activeWorkspace = {
          id: `ws_${wsCreates}`,
          path,
          title,
          sessionIds: [],
          attachSession: async (sid) => { activeWorkspace.sessionIds.push(sid); attached.push({ ws: activeWorkspace.id, sid }) },
        }
        return activeWorkspace
      },
    }

    let failOnce = false
    const sessionController = {
      create: async ({ workspaceId }) => {
        if (failOnce) {
          failOnce = false
          throw Object.assign(new Error('missing workspace'), { code: 'workspace/not-found', details: { workspaceId } })
        }
        sessionSeq += 1
        return { sessionId: `sess_${sessionSeq}`, workspaceId }
      },
      rename: async (args) => { renamed.push(args) },
      prompt: async (args) => { prompts.push(args); return { accepted: true } },
    }

    const ctx = { get: (k) => (k === 'sessionController' ? sessionController : k === 'workspaceRegistry' ? workspaceRegistry : undefined) }
    assert.deepEqual(getNativeSessionCapabilities(ctx), { available: true, canPrompt: true, hasWorkspaceRegistry: true })

    const mgr = createNativeSessionManager(ctx, { reportDir: tmpDir })
    const r1 = await mgr.createSession({ query: '测试查询 A', modeLabel: '全网搜索', answer: '初答', cards: [{ index: 1, title: 'T1', url: 'https://a.test' }] })
    assert.equal(r1.ok, true)
    assert.equal(r1.sessionId, 'sess_1')
    assert.equal(r1.workspaceId, 'ws_1')
    assert.equal(r1.prompted, true)
    assert.equal(wsCreates, 1)
    assert.equal(renamed.length, 1)
    assert.equal(prompts.length, 1)

    // 第二次复用已缓存的 workspace
    const r2 = await mgr.createSession({ query: '测试查询 B', autoPrompt: false })
    assert.equal(r2.sessionId, 'sess_2')
    assert.equal(r2.prompted, false)
    assert.equal(wsCreates, 1)

    // 模拟宿主删掉了工作区触发 workspace/not-found，应自动重建并重试成功
    failOnce = true
    const r3 = await mgr.createSession({ query: '测试查询 C', autoPrompt: false })
    assert.equal(r3.sessionId, 'sess_3')
    assert.equal(r3.workspaceId, 'ws_2')
    assert.equal(wsCreates, 2)
    assert.equal(attached.length, 3)
  } finally {
    rmSync(tmpDir, { recursive: true, force: true })
  }
})

test('createNativeSessionManager: compatible with DSH 0.4.0-alpha.1 v3 Workspace (no path or status method)', async () => {
  const tmpDir = mkdtempSync(join(tmpdir(), 'argo-native-session-v3-'))
  try {
    const envs = new Map()
    let activeWorkspace = null
    const workspaceRegistry = {
      environments: {
        mainDirectory: (envId) => envs.get(envId)?.[0]?.path,
      },
      get: (id) => (activeWorkspace && activeWorkspace.id === id ? activeWorkspace : undefined),
      create: async (path, title) => {
        const defaultEnvironmentId = 'env_v3_1'
        envs.set(defaultEnvironmentId, [{ kind: 'dir', path }])
        // 严格模拟 v0.4.0-alpha.1：无 Workspace.path，无 Workspace.status()
        activeWorkspace = {
          id: 'ws_v3_1',
          defaultEnvironmentId,
          title,
          sessionIds: [],
          attachSession: async (sid) => { activeWorkspace.sessionIds.push(sid) },
        }
        return activeWorkspace
      },
    }
    const sessionController = {
      create: async ({ workspaceId }) => ({ sessionId: 'sess_v3_1', workspaceId }),
      rename: async () => {},
      prompt: async () => ({ accepted: true }),
    }
    const ctx = { get: (k) => (k === 'sessionController' ? sessionController : k === 'workspaceRegistry' ? workspaceRegistry : undefined) }
    const mgr = createNativeSessionManager(ctx, { reportDir: tmpDir })
    const res = await mgr.createSession({ query: 'v3 workspace smoke', autoPrompt: false })
    assert.equal(res.ok, true)
    assert.equal(res.workspaceId, 'ws_v3_1')
    assert.equal(activeWorkspace.path, undefined)
    assert.equal(activeWorkspace.status, undefined)
    assert.deepEqual(activeWorkspace.sessionIds, ['sess_v3_1'])
  } finally {
    rmSync(tmpDir, { recursive: true, force: true })
  }
})

test('workbench routes: enforces host auth, serves 304 ETag for static JS, and handles /argo/api/native-session', async () => {
  const rejectCtx = { connection: { admit: () => ({ rejection: 401 }) } }
  const rejectHandler = createWorkbenchHandler(rejectCtx, {}, () => ({}))
  try {
    const rUnauth = mockRes()
    await rejectHandler(mockReq('GET', '/argo/api/health'), rUnauth)
    assert.equal(rUnauth.statusCode, 401)
    assert.equal(rUnauth.json().error, 'unauthorized')

    // DSH 0.3 peer 传入时放行
    const rPeer = mockRes()
    await rejectHandler(mockReq('GET', '/argo/api/health'), rPeer, { id: 'authenticated-peer' })
    assert.equal(rPeer.statusCode, 200)
    assert.equal(rPeer.json().nativeSession.available, false)

    // 静态 JS 返回 ETag，携带 If-None-Match 命中 304
    const rStatic1 = mockRes()
    await rejectHandler(mockReq('GET', '/argo/workbench-client.js'), rStatic1)
    assert.equal(rStatic1.statusCode, 200)
    const etag = rStatic1.headers.etag
    assert.ok(etag && etag.startsWith('"'))

    const rStatic2 = mockRes()
    await rejectHandler(mockReq('GET', '/argo/workbench-client.js', null, { 'if-none-match': etag }), rStatic2)
    assert.equal(rStatic2.statusCode, 304)
    assert.equal(rStatic2.text(), '')

    // 无 sessionController 时 /argo/api/native-session 返回 503
    const r503 = mockRes()
    await rejectHandler(mockReq('POST', '/argo/api/native-session', { query: 'hello' }), r503, { id: 'authenticated-peer' })
    assert.equal(r503.statusCode, 503)
    assert.equal(r503.json().error, 'NATIVE_SESSION_UNAVAILABLE')
  } finally {
    rejectHandler.dispose()
  }
})
