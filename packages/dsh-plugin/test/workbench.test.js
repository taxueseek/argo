import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { Readable } from 'node:stream'
import { buildSearchCliArgs, createWorkbenchHandler } from '../dsh/workbench.js'

function mockReq(method, url, bodyObj = null) {
  const req = bodyObj !== null ? Readable.from([Buffer.from(JSON.stringify(bodyObj))]) : new EventEmitter()
  req.method = method
  req.url = url
  req.headers = { host: '127.0.0.1:8080' }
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
    // 保真 Node 语义：flushHeaders 后再 setHeader 抛 ERR_HTTP_HEADERS_SENT
    flushHeaders() { this.headersSent = true },
    setHeader(k, v) {
      if (this.headersSent) throw new Error('ERR_HTTP_HEADERS_SENT')
      headers[k.toLowerCase()] = v
    },
    writeHead(code, hdrs = {}) {
      this.statusCode = code
      for (const [k, v] of Object.entries(hdrs)) headers[k.toLowerCase()] = v
    },
    write(data = '') { chunks += String(data); return true },
    end(data = '') {
      chunks += String(data)
      this.writableEnded = true
    },
    json() { return JSON.parse(chunks || '{}') },
    text() { return chunks },
    headers,
  }
}

test('workbench /argo/api/health exposes local mode, argoSearch (legacy egoSearch) and breaker summary', async () => {
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    const res = mockRes()
    await handler(mockReq('GET', '/argo/api/health'), res)
    assert.equal(res.statusCode, 200, res.text())
    const data = res.json()
    assert.equal(data.ok, true)
    assert.ok(Array.isArray(data.modes))
    assert.ok(data.modes.some(m => m.id === 'local'))
    assert.ok(data.modes.some(m => m.id === 'plugin'))
    assert.equal(typeof data.argoSearch?.enabled, 'boolean')
    assert.equal(typeof data.egoSearch?.enabled, 'boolean')
    assert.equal(typeof data.breaker?.total, 'number')
  } finally {
    handler.dispose()
  }
})

test('workbench pro-mode status reads the state file the Python sub-skill writes', async () => {
  // 2026-12-18 之前：只读旧环境名 EGO_SEARCH_STATE，默认路径是 <状态根>/ego-search.json；
  // Python 写的是 <状态根>/argo-search/pro-mode.json（或跟随旧的 ego-search/）。默认安装下
  // 专业模式开着，工作台复选框却显示未开启，点开后又弹回去。解析序必须与 Python 一致。
  const stateRoot = mkdtempSync(join(tmpdir(), 'argo-pro-mode-'))
  const keys = ['ARGO_SEARCH_STATE', 'EGO_SEARCH_STATE', 'ARGO_SEARCH_STATE_DIR', 'EGO_SEARCH_STATE_DIR', 'XDG_STATE_HOME']
  const saved = Object.fromEntries(keys.map(k => [k, process.env[k]]))
  const stamp = '2026-08-11T23:07:59'
  const write = (file, enabled) => { mkdirSync(dirname(file), { recursive: true }); writeFileSync(file, JSON.stringify({ enabled, enabled_at: stamp })) }
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  const readStatus = async () => { const res = mockRes(); await handler(mockReq('GET', '/argo/api/health'), res); return res.json().argoSearch }
  const newFile = join(stateRoot, 'argo-search', 'pro-mode.json'), oldFile = join(stateRoot, 'ego-search', 'pro-mode.json')
  try {
    for (const k of keys) delete process.env[k]
    process.env.XDG_STATE_HOME = stateRoot
    // 1) 默认安装：只有新目录
    write(newFile, true)
    assert.deepEqual(await readStatus(), { enabled: true, enabledAt: stamp }, '默认安装必须读到 Python 写的新目录状态')
    // 2) 只有旧目录有数据：跟随旧目录
    rmSync(join(stateRoot, 'argo-search'), { recursive: true })
    write(oldFile, false)
    assert.deepEqual(await readStatus(), { enabled: false, enabledAt: stamp }, '只有旧目录时必须跟随旧目录（读到的是旧文件，不是默认未开启）')
    // 3) 新旧都在：以新目录为准
    write(newFile, true)
    assert.equal((await readStatus()).enabled, true, '新旧目录都在时以新目录为准')
    // 4) 新环境名直接指定文件，优先于目录
    const override = join(stateRoot, 'override.json'); write(override, false)
    process.env.ARGO_SEARCH_STATE = override
    assert.equal((await readStatus()).enabled, false, 'ARGO_SEARCH_STATE 必须被读取且优先')
    // 5) 旧环境名回退
    delete process.env.ARGO_SEARCH_STATE
    process.env.EGO_SEARCH_STATE = override
    assert.equal((await readStatus()).enabled, false, 'EGO_SEARCH_STATE 回退必须生效')
    // 6) 目录覆盖：新名与旧名都指向其下的 pro-mode.json
    for (const name of ['ARGO_SEARCH_STATE_DIR', 'EGO_SEARCH_STATE_DIR']) {
      delete process.env.EGO_SEARCH_STATE
      const dir = join(stateRoot, `dir-${name}`); write(join(dir, 'pro-mode.json'), true)
      process.env[name] = dir
      assert.equal((await readStatus()).enabled, true, `${name} 必须被读取`)
      delete process.env[name]
    }
  } finally {
    handler.dispose()
    rmSync(stateRoot, { recursive: true, force: true })
    for (const [k, v] of Object.entries(saved)) { if (v === undefined) delete process.env[k]; else process.env[k] = v }
  }
})

test('workbench serves workbench-client.js and rejects missing query on /argo/api/stream', async () => {
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    const resJs = mockRes()
    await handler(mockReq('GET', '/argo/workbench-client.js'), resJs)
    assert.equal(resJs.statusCode, 200)
    assert.ok(resJs.text().includes('mountArgoWorkbench'))

    const resErr = mockRes()
    await handler(mockReq('GET', '/argo/api/stream?mode=plugin'), resErr)
    assert.equal(resErr.statusCode, 400)
    assert.equal(resErr.json().error, 'missing_query')
  } finally {
    handler.dispose()
  }
})

test('workbench /argo/api/suggestions adapts to mode and DSH locale', async () => {
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    const resZh = mockRes()
    await handler(mockReq('GET', '/argo/api/suggestions?mode=hotspot&lang=zh'), resZh)
    assert.equal(resZh.statusCode, 200)
    const zh = resZh.json()
    assert.equal(zh.ok, true)
    assert.equal(zh.lang, 'zh')
    assert.ok(zh.items.length > 0)

    const resEn = mockRes()
    await handler(mockReq('GET', '/argo/api/suggestions?mode=plugin&lang=en'), resEn)
    assert.equal(resEn.statusCode, 200)
    const en = resEn.json()
    assert.equal(en.ok, true)
    assert.equal(en.lang, 'en')
    assert.ok(en.items.length > 0)
    const enTags = new Set(['For You', 'Hot', 'Watch', 'Recent', 'Guide'])
    assert.ok(en.items.every(it => enTags.has(it.tag)))
  } finally {
    handler.dispose()
  }
})

test('workbench uses host default model without overriding maxTokens and surfaces real LLM failure', async () => {
  let capturedOpts
  const mockCtx = {
    get(name) {
      if (name === 'agentDefaultModel') return { currentSelection: () => ({ provider: 'commandcode', model: 'deepseek/deepseek-v4.1-flash' }) }
      if (name === 'llm') {
        return {
          async *stream(opts) {
            capturedOpts = opts
            yield { type: 'finish', reason: { kind: 'error', failure: { message: 'finish_reason=length' } } }
          },
        }
      }
      return undefined
    },
  }
  const handler = createWorkbenchHandler(mockCtx, {}, () => ({}))
  try {
    const res = mockRes()
    await handler(mockReq('POST', '/argo/api/followup', {
      query: 'test',
      mode: 'general',
      question: 'why?',
      cards: [{ index: 1, title: 'T', url: 'https://example.com', domain: 'example.com', snippet: 'S' }],
    }), res)
    assert.equal(res.statusCode, 200, res.text())
    assert.equal(capturedOpts.provider, 'commandcode')
    assert.equal(capturedOpts.model, 'deepseek/deepseek-v4.1-flash')
    assert.equal(capturedOpts.maxTokens, undefined)
    assert.equal(capturedOpts.reasoningEffort, undefined)
    assert.ok(res.text().includes('commandcode/deepseek/deepseek-v4.1-flash'))
    assert.ok(res.text().includes('finish_reason=length'))
    assert.ok(!res.text().includes('未配置默认模型'))
  } finally {
    handler.dispose()
  }
})

test('workbench followup tolerates null cards/history entries without hanging the SSE response', async () => {
  // 2026-11-18 实跑复现：cards:[null] 在 flushHeaders 后于 buildEvidenceContext
  // 抛 TypeError → catch 落 sendJson → setHeader 二次抛 ERR_HTTP_HEADERS_SENT
  // → 响应永久悬挂。修复=入口元素过滤 + sendJson 判 headersSent 改发 SSE failure。
  let capturedMessages
  const mockCtx = {
    get(name) {
      if (name === 'agentDefaultModel') return { currentSelection: () => ({ provider: 'p', model: 'm' }) }
      if (name === 'llm') {
        return {
          async *stream(opts) {
            capturedMessages = opts.messages
            yield { type: 'finish', reason: { kind: 'stop' } }
          },
        }
      }
      return undefined
    },
  }
  const handler = createWorkbenchHandler(mockCtx, {}, () => ({}))
  try {
    const res = mockRes()
    await handler(mockReq('POST', '/argo/api/followup', {
      query: 'test',
      mode: 'general',
      question: 'why?',
      cards: [null, 'garbage', { index: 1, title: 'T', url: 'https://example.com', domain: 'example.com', snippet: 'S' }],
      history: [null, { role: 'user', text: 'previous turn' }],
    }), res)
    assert.equal(res.statusCode, 200)
    assert.equal(res.writableEnded, true, '响应必须干净收尾，不得悬挂')
    assert.ok(res.text().includes('event: done'), `应以 done 事件收尾，实际: ${res.text().slice(-160)}`)
    // 合法 history 条目应过滤后到达模型（null 条目被剔除、合法条目保留）
    const flattened = JSON.stringify(capturedMessages)
    assert.ok(flattened.includes('previous turn'), '合法 history 条目应到达模型')
    assert.ok(!flattened.includes('null'), 'null 条目不得混入 messages')
  } finally {
    handler.dispose()
  }
})

test('workbench CLI args keep every flag before `--` so dash-leading queries stay literal', () => {
  const args = buildSearchCliArgs('--list-engines', 'general', true, { verify: 2 })
  const sep = args.indexOf('--')
  assert.ok(sep > 0, `必须存在 -- 分隔，实际 ${JSON.stringify(args)}`)
  assert.equal(args[sep + 1], '--list-engines', 'query 必须紧跟 -- 之后')
  assert.equal(args[args.length - 1], '--list-engines')
  assert.ok(args.slice(0, sep).includes('--json'), 'flag 必须全部前置到 -- 之前')
  assert.ok(args.slice(0, sep).includes('--no-cache'), 'refresh 的 --no-cache 也须前置')
  assert.ok(!args.slice(0, sep).includes('--envelope'), '默认不附冗余 --envelope')
  assert.ok(!args.slice(0, sep).includes('--list-engines'), 'query 不得混入 flag 区')
})

test('workbench modes map to --intent for real vertical engine boost', () => {
  const acad = buildSearchCliArgs('transformer', 'academic')
  assert.ok(acad.includes('--intent') && acad[acad.indexOf('--intent') + 1] === 'academic')
  const hot = buildSearchCliArgs('AI 政策', 'hotspot')
  assert.ok(hot.includes('--intent') && hot[hot.indexOf('--intent') + 1] === 'news')
  const soc = buildSearchCliArgs('Claude Code', 'general', false, { intent: 'social' })
  assert.ok(soc.includes('--intent') && soc[soc.indexOf('--intent') + 1] === 'social')
})

test('workbench /argo/api/local-inspect and /argo/api/note-study bridge local-seek and note study', async () => {
  const calls = []
  const handler = createWorkbenchHandler(
    { get: () => null },
    { localSearchPath: process.cwd() },
    null,
    {
      runInspectCli: async (cliArgs) => {
        calls.push(cliArgs)
        return { ok: true, symbol: 'resolve_intent', start: 78, end: 193, content: '78: def resolve_intent(' }
      },
      runNoteCli: async (cliArgs, opts) => {
        calls.push({ cliArgs, hasStdin: Boolean(opts?.stdin) })
        return { kind: 'study', note: '/tmp/demo-note.md' }
      },
    },
  )

  const allowedFile = join(process.cwd(), 'scripts', 'intent_router.py')
  const res1 = mockRes()
  await handler(mockReq('POST', '/argo/api/local-inspect', {
    path: `file://${allowedFile}`,
    symbol: 'resolve_intent',
  }), res1)
  assert.equal(res1.statusCode, 200)
  const b1 = res1.json()
  assert.equal(b1.ok, true)
  assert.equal(b1.symbol, 'resolve_intent')
  assert.deepEqual(calls[0], ['seek', '--json', '--symbol-body', 'resolve_intent', '--', allowedFile])

  // 路径边界防护：越界绝对路径与 ../ 穿越均返回 403 且绝不触发 CLI
  const resEscapeAbs = mockRes()
  await handler(mockReq('POST', '/argo/api/local-inspect', {
    path: '/etc/passwd',
    lines: '1-5',
  }), resEscapeAbs)
  assert.equal(resEscapeAbs.statusCode, 403)
  assert.equal(resEscapeAbs.json().error, 'path_outside_root')

  const resEscapeRel = mockRes()
  await handler(mockReq('POST', '/argo/api/local-inspect', {
    path: '../../../etc/passwd',
    lines: '1-5',
  }), resEscapeRel)
  assert.equal(resEscapeRel.statusCode, 403)
  assert.equal(resEscapeRel.json().error, 'path_outside_root')
  assert.equal(calls.length, 1)

  const res2 = mockRes()
  await handler(mockReq('POST', '/argo/api/note-study', {
    title: 'Test Note',
    payload: { query: 'q', results: [{ title: 'T', url: 'https://example.org/1', snippet: 'S' }] },
  }), res2)
  assert.equal(res2.statusCode, 200)
  const b2 = res2.json()
  assert.equal(b2.ok, true)
  assert.equal(b2.note, '/tmp/demo-note.md')
  assert.equal(calls[1].hasStdin, true)
  assert.ok(calls[1].cliArgs.includes('--from-json'))
})

test('workbench-io cross-platform helpers handle win32 PATH and shebang wrapping', async () => {
  const { mergedLaunchdPath, resolveSpawnCommand } = await import('../dsh/workbench-io.js')
  const winPath = mergedLaunchdPath({ Path: 'C:\\Windows\\System32;C:\\Python312' }, 'win32')
  assert.equal(winPath, 'C:\\Windows\\System32;C:\\Python312')
  assert.ok(!winPath.includes('/opt/homebrew/bin:'))

  const wrapped = resolveSpawnCommand('C:\\repo\\bin\\argo', ['search', '--json'], { ARGO_PYTHON: 'py' }, 'win32')
  assert.deepEqual(wrapped, { cmd: 'py', argv: ['C:\\repo\\bin\\argo', 'search', '--json'] })

  const posix = resolveSpawnCommand('/repo/bin/argo', ['search', '--json'], {}, 'darwin')
  assert.deepEqual(posix, { cmd: '/repo/bin/argo', argv: ['search', '--json'] })
})

test('workbench research gate passes when stats are supplied alongside valid citations', async () => {
  const { evaluateGates } = await import('../dsh/wide-research.js')
  const gate = evaluateGates({
    answer: '核心结论基于多源证据 [1][2][3]。',
    sources: [
      { url: 'https://a.example.com/1', title: 'A', domain: 'a.example.com' },
      { url: 'https://b.example.com/2', title: 'B', domain: 'b.example.com' },
      { url: 'https://c.example.com/3', title: 'C', domain: 'c.example.com' },
    ],
    tracks: [{ id: 't1', title: 'T1' }],
    warnings: [],
    stats: { sourceCount: 3, completedTracks: 1, failedTracks: 0 },
  })
  assert.equal(gate.passed, true)
})

test('index apply re-registers envResolver after dispose (HMR safe) and sets rc.5 provider metadata', async () => {
  const { apply } = await import('../dsh/index.js')
  const { resolveEnv } = await import('../dsh/runner.js')
  const cleanups = []
  const registered = []
  const mkCtx = () => ({
    effect: (fn) => { const off = fn(); if (typeof off === 'function') cleanups.push(off) },
    tools: { register: () => () => {}, guard: () => () => {} },
    subagents: {},
    systemPrompt: { section: () => () => {} },
    web: {
      registerSearchProvider: (p) => { registered.push(p); return () => {} },
      registerFetchProvider: (p) => { registered.push(p); return () => {} },
      search: async () => ({ sources: [] }),
      searchReady: async () => true,
    },
    get: () => undefined,
  })
  apply(mkCtx(), { nativeTools: [] })
  while (cleanups.length) cleanups.pop()()
  // 二次 apply 模拟同进程 HMR 重载
  apply(mkCtx(), { nativeTools: [], argoEnv: ['ARGO_NO_CACHE=1'] })
  const env = await resolveEnv({}, { argoEnv: ['ARGO_NO_CACHE=1'], keyRefs: [] })
  assert.equal(env?.ARGO_NO_CACHE, '1')
  const searchProv = registered.find(p => p.id === 'argo' && typeof p.search === 'function')
  assert.ok(searchProv?.title)
  assert.ok(searchProv?.description)
  assert.equal(typeof searchProv?.ready, 'function')
  while (cleanups.length) cleanups.pop()()
})

test('workbench /argo/api/* enforces TCP peer loopback fence against spoofed headers', async () => {
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    // 局域网对端即使伪造 Host: 127.0.0.1 + X-Forwarded-For: 127.0.0.1 且不带 Origin 也必须被拒
    const lanReq = mockReq('GET', '/argo/api/health')
    lanReq.socket = { remoteAddress: '192.168.1.50' }
    lanReq.headers = { host: '127.0.0.1:8080', 'x-forwarded-for': '127.0.0.1' }
    const lanRes = mockRes()
    await handler(lanReq, lanRes)
    assert.equal(lanRes.statusCode, 403)
    assert.equal(lanRes.json().error, 'forbidden_origin')

    // 本机 IPv4-mapped 回环放行，但跨站 Origin 仍被拦（防 DNS rebinding）
    const okReq = mockReq('GET', '/argo/api/health')
    okReq.socket = { remoteAddress: '::ffff:127.0.0.1' }
    const okRes = mockRes()
    await handler(okReq, okRes)
    assert.equal(okRes.statusCode, 200)

    const badOriginReq = mockReq('GET', '/argo/api/health')
    badOriginReq.socket = { remoteAddress: '127.0.0.1' }
    badOriginReq.headers = { host: '127.0.0.1:8080', origin: 'https://evil.example' }
    const badOriginRes = mockRes()
    await handler(badOriginReq, badOriginRes)
    assert.equal(badOriginRes.statusCode, 403)
  } finally {
    handler.dispose()
  }
})

test('workbench /argo/api/auth-status triggers background live verification once', async () => {
  const verifyCalls = []
  const handler = createWorkbenchHandler({}, {}, () => ({}), {
    runAuthCli: async (cliArgs) => {
      if (cliArgs[1] === 'status') return { profiles: [{ site: 'x.com', created: '2026-11-20' }] }
      if (cliArgs[1] === 'verify') {
        verifyCalls.push(cliArgs[2])
        return { ok: true, site: cliArgs[2], state: 'ready' }
      }
      return {}
    },
  })
  try {
    const rAuth1 = mockRes()
    await handler(mockReq('GET', '/argo/api/auth-status'), rAuth1)
    assert.equal(rAuth1.statusCode, 200)
    assert.equal(rAuth1.json().profiles[0].site, 'x.com')
    await new Promise((r) => setTimeout(r, 10))
    assert.deepEqual(verifyCalls, ['x.com'], '冷启动未核验站点应在后台静默触发一次活体复核')

    const rAuth2 = mockRes()
    await handler(mockReq('GET', '/argo/api/auth-status'), rAuth2)
    assert.equal(rAuth2.json().profiles[0].verification.state, 'ready')
  } finally {
    handler.dispose()
  }
})

test('workbench suggestions rank daily hotspots by user interest and enforce once-daily schedule', async () => {
  const { buildSuggestions, isDailyRefreshDue } = await import('../dsh/workbench-suggestions.js')
  const store = {
    refreshTime: '09:00',
    lastRefreshedDate: '2026-11-19',
    lastRefreshedAt: '2026-11-19T01:00:00.000Z',
    zh: ['某明星新剧官宣定档', 'DeepSeek 新一代推理模型架构解析', '今日全国天气降温预警'],
    en: [],
  }
  const out = buildSuggestions('general', 'zh', false, {
    hotspotStore: store,
    watches: [{ query: 'DeepSeek 推理模型进展' }],
    recentQueries: ['DeepSeek 成本对比'],
  })
  assert.equal(out.items[0].query, 'DeepSeek 新一代推理模型架构解析', '命中用户兴趣词的热点应置顶')
  assert.equal(out.items[0].source, 'hotspot-matched')
  assert.equal(out.items.some((x) => x.source === 'fallback'), false, '有真实信号时静态兜底模板不得抢位')

  // 一天更新一次判据：未到点 false、到点且未刷 true、当天已刷 false
  assert.equal(isDailyRefreshDue(store, new Date('2026-11-20T08:59:00')), false)
  assert.equal(isDailyRefreshDue(store, new Date('2026-11-20T09:00:00')), true)
  assert.equal(isDailyRefreshDue({ ...store, lastRefreshedDate: '2026-11-20' }, new Date('2026-11-20T18:00:00')), false)

  // /argo/api/suggestions/config 校验非法时间并返回更新后的每日时间
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    const rBad = mockRes()
    await handler(mockReq('POST', '/argo/api/suggestions/config', { refreshTime: '25:99' }), rBad)
    assert.equal(rBad.statusCode, 400)
    const rOk = mockRes()
    await handler(mockReq('POST', '/argo/api/suggestions/config', { refreshTime: '09:00' }), rOk)
    assert.equal(rOk.statusCode, 200)
    assert.equal(rOk.json().refreshTime, '09:00')
  } finally {
    handler.dispose()
  }
})

test('refreshDailyHotspots: 全失败不盖当日章并记 lastFailedAt,拿到新数据才盖章', async () => {
  const { mkdtempSync } = await import('node:fs')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const prevState = process.env.ARGO_STATE_DIR
  process.env.ARGO_STATE_DIR = mkdtempSync(join(tmpdir(), 'argo-wb-hotspot-'))
  try {
    const { refreshDailyHotspots } = await import('../dsh/workbench-suggestions.js')
    const now = new Date('2026-11-20T09:00:00')
    const emptyCli = async () => ({ results: [] })

    // 全失败:保留旧章(当日仍 due,定时器可重试),写 lastFailedAt 供 1h 退避
    const failed = await refreshDailyHotspots({
      runCli: emptyCli, now,
    })
    assert.equal(failed.lastRefreshedDate, '', '全失败不得盖当日章')
    assert.ok(failed.lastFailedAt, '全失败须记 lastFailedAt')
    assert.equal(failed.lastRefreshedAt, '')

    // 成功:盖当日章,清除 lastFailedAt
    const okCli = async () => ({ results: [{ title: '今日全新热搜条目测试样例' }] })
    const ok = await refreshDailyHotspots({ runCli: okCli, now })
    assert.equal(ok.lastRefreshedDate, '2026-11-20')
    assert.ok(ok.lastRefreshedAt)
    assert.equal(ok.lastFailedAt, undefined, '成功后不得残留失败标记')
    assert.equal(ok.zh.length, 1)
  } finally {
    process.env.ARGO_STATE_DIR = prevState
  }
})

test('refreshDailyHotspots: 跨进程锁让路——他进程持锁时不重复抓取', async () => {
  const { closeSync, mkdtempSync, openSync, unlinkSync } = await import('node:fs')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const prevState = process.env.ARGO_STATE_DIR
  const stateDir = mkdtempSync(join(tmpdir(), 'argo-wb-lock-'))
  process.env.ARGO_STATE_DIR = stateDir
  try {
    const { refreshDailyHotspots } = await import('../dsh/workbench-suggestions.js')
    // 模拟另一宿主持锁:先造锁文件,再触发刷新
    const lockPath = join(stateDir, 'workbench-hotspots.json.lock')
    const lockFd = openSync(lockPath, 'wx')
    try {
      let cliCalls = 0
      const out = await refreshDailyHotspots({
        runCli: async () => { cliCalls += 1; return { results: [{ title: '不该被抓取的条目样例' }] } },
        now: new Date('2026-11-21T09:00:00'),
      })
      assert.equal(cliCalls, 0, '持锁期间他进程不得发起 CLI 抓取')
      assert.equal(out.zh.length, 0, '让路时返回现有 store')
    } finally {
      closeSync(lockFd)
      unlinkSync(lockPath)
    }
    // 锁释放后正常抓取
    const out2 = await refreshDailyHotspots({
      runCli: async () => ({ results: [{ title: '锁释放后的真实热搜条目' }] }),
      now: new Date('2026-11-21T09:01:00'),
    })
    assert.equal(out2.zh.length, 1)
  } finally {
    process.env.ARGO_STATE_DIR = prevState
  }
})

test('resolveArgoBin: ARGO_BIN 显式覆盖 > monorepo > install venv > PATH 裸名', async () => {
  const { existsSync } = await import('node:fs')
  const { homedir } = await import('node:os')
  const { dirname, join } = await import('node:path')
  const { fileURLToPath } = await import('node:url')
  const { resolveArgoBin } = await import('../dsh/workbench-io.js')
  // 显式覆盖最优先(用户指路,零猜测)
  assert.equal(resolveArgoBin({ ARGO_BIN: '/custom/argo' }), '/custom/argo')
  // 无覆盖时按候选链取第一个存在的:monorepo > install.sh 默认 venv > 裸名走 PATH
  const here = join(dirname(dirname(fileURLToPath(import.meta.url))), 'dsh')
  const chain = [
    join(here, '..', '..', '..', 'bin', 'argo'),
    join(homedir(), '.local', 'share', 'argo', '.venv', 'bin', 'argo'),
    'argo',
  ]
  const expected = chain.find((p, i) => i === chain.length - 1 || existsSync(p))
  assert.equal(resolveArgoBin({}), expected)
})

test('workbench hotspot mode bypasses --intent news for hot-list queries and drops dead plugin --domain', () => {
  // 榜单类查询走 Argo 原生 hot_trending 多平台热榜路由，不被 --intent news 锁死单引擎 deepseek_search
  const hotList = buildSearchCliArgs('今日热榜', 'hotspot')
  assert.ok(!hotList.includes('--intent'), `榜单查询不应带 --intent: ${hotList.join(' ')}`)
  assert.ok(!hotList.includes('--since'), `榜单查询不应带 --since: ${hotList.join(' ')}`)
  // 普通热点事件仍走 --intent news
  const newsEvent = buildSearchCliArgs('AI 政策', 'hotspot')
  assert.ok(newsEvent.includes('--intent') && newsEvent[newsEvent.indexOf('--intent') + 1] === 'news')
  // plugin 模式不再传无效死参数 --domain dsh_plugin_search
  const pluginArgs = buildSearchCliArgs('argo plugin', 'plugin')
  assert.ok(!pluginArgs.includes('--domain'), `plugin 模式不应传无效 --domain: ${pluginArgs.join(' ')}`)
})

test('refreshDailyHotspots: 中文热榜覆盖 4+ 主流平台且轮询交错取样不被前两源占满', async () => {
  const { mkdtempSync } = await import('node:fs')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const prevState = process.env.ARGO_STATE_DIR
  process.env.ARGO_STATE_DIR = mkdtempSync(join(tmpdir(), 'argo-wb-rr-'))
  try {
    const { refreshDailyHotspots } = await import('../dsh/workbench-suggestions.js')
    const calledZh = []
    const out = await refreshDailyHotspots({
      runCli: async (args) => {
        const eng = args[args.indexOf('--engine') + 1]
        if (!['hackernews', 'x_trending'].includes(eng)) calledZh.push(eng)
        return {
          results: Array.from({ length: 8 }, (_, i) => ({
            title: `${eng}平台热点新闻第${i + 1}条样本`,
          })),
        }
      },
      now: new Date('2026-11-25T09:00:00'),
    })
    assert.ok(calledZh.length >= 4, `中文热榜源应覆盖至少 4 个平台，实得: ${calledZh}`)
    const represented = new Set(out.zh.map(t => t.split('平台')[0]))
    assert.ok(represented.size >= 4, `轮询交错后至少 4 个平台须进入热榜池，实得: ${[...represented]}`)
  } finally {
    process.env.ARGO_STATE_DIR = prevState
  }
})

test('workbench buildSuggestions: 读取 usage_log/query.jsonl 近期常搜不因缺 import 瘫痪', async () => {
  const { mkdirSync, mkdtempSync, writeFileSync } = await import('node:fs')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const prevState = process.env.ARGO_STATE_DIR
  const stateDir = mkdtempSync(join(tmpdir(), 'argo-wb-recent-'))
  mkdirSync(join(stateDir, 'usage_log'), { recursive: true })
  writeFileSync(
    join(stateDir, 'usage_log', 'query.jsonl'),
    JSON.stringify({ query: '量子计算最新突破', count: 5 }) + '\n',
    'utf8',
  )
  process.env.ARGO_STATE_DIR = stateDir
  try {
    const { buildSuggestions } = await import('../dsh/workbench-suggestions.js')
    const res = buildSuggestions('general', 'zh', false, {
      hotspotStore: { refreshTime: '08:30', lastRefreshedDate: '', lastRefreshedAt: '', zh: [], en: [] },
      watches: [],
    })
    assert.ok(
      res.items.some(it => it.source === 'history' && it.query === '量子计算最新突破'),
      `应从 query.jsonl 读出近期常搜，实得: ${JSON.stringify(res.items)}`,
    )
  } finally {
    process.env.ARGO_STATE_DIR = prevState
  }
})

test('workbench followup attaches DSH MessageSource on assistant/user history so LlmRuntime.forAdapter never throws on replayState (issue #63)', async () => {
  // 复现 taxueseek/argo#63：DSH dsh-llm 的 forAdapter 对 assistant 消息直接读取
  // message.source.replayState（不判空），缺 source 会抛 TypeError 并被转成
  // finish(kind=error)。修复必须保留 assistant 角色并补齐 DSH ModelMessageSource。
  let capturedMessages = []
  const mockCtx = {
    get(name) {
      if (name === 'agentDefaultModel') {
        return { currentSelection: () => ({ provider: 'deepseek', model: 'deepseek-chat' }) }
      }
      if (name === 'llm') {
        return {
          async *stream(opts) {
            // 模拟 @deepseek-ai/dsh-llm LlmRuntime.forAdapter 的真实契约（不判空读取 replayState）
            for (const msg of opts.messages) {
              if (msg.role === 'assistant') {
                const replayState = msg.source.replayState
                assert.equal(replayState, undefined)
              }
            }
            capturedMessages = opts.messages
            yield { type: 'text-delta', text: '追问回答 [1]' }
            yield { type: 'finish', reason: { kind: 'stop' } }
          },
        }
      }
      return undefined
    },
  }
  const handler = createWorkbenchHandler(mockCtx, {}, () => ({}))
  try {
    const res = mockRes()
    await handler(mockReq('POST', '/argo/api/followup', {
      query: 'Argo 搜索测试',
      mode: 'general',
      question: '再展开讲讲',
      cards: [{ index: 1, title: 'T', url: 'https://example.com', domain: 'example.com', snippet: 'S' }],
      history: [
        { role: 'assistant', text: '第一轮回答 [1]' },
        { role: 'user', text: '上一轮追问' },
        { role: 'assistant', text: '第二轮回答 [1]' },
      ],
    }), res)
    assert.equal(res.statusCode, 200)
    assert.ok(res.text().includes('追问回答 [1]'), `应正常流式返回追问结果，实得: ${res.text()}`)
    assert.ok(res.text().includes('{"ok":true}'), `done 事件应为 ok:true，实得: ${res.text()}`)

    const assistants = capturedMessages.filter(m => m.role === 'assistant')
    assert.equal(assistants.length, 2, '应保留历史中的 assistant 角色而非降级为 user')
    for (const msg of assistants) {
      assert.deepEqual(msg.source, {
        kind: 'model',
        provider: 'deepseek',
        model: 'deepseek-chat',
      })
    }
    const users = capturedMessages.filter(m => m.role === 'user')
    assert.ok(users.length >= 3)
    for (const msg of users) {
      assert.deepEqual(msg.source, { kind: 'user' })
    }
  } finally {
    handler.dispose()
  }
})

test('workbench followup filters blank history entries before slicing and preserves model name on thrown stream error', async () => {
  let capturedMessages = []
  const okCtx = {
    get(name) {
      if (name === 'agentDefaultModel') return { currentSelection: () => ({ provider: 'deepseek', model: 'deepseek-chat' }) }
      if (name === 'llm') {
        return {
          async *stream(opts) {
            capturedMessages = opts.messages
            yield { type: 'text-delta', text: 'ok' }
            yield { type: 'finish', reason: { kind: 'stop' } }
          },
        }
      }
      return undefined
    },
  }
  const okHandler = createWorkbenchHandler(okCtx, {}, () => ({}))
  try {
    const res = mockRes()
    await okHandler(mockReq('POST', '/argo/api/followup', {
      query: 'test',
      mode: 'general',
      question: 'q?',
      cards: [{ index: 1, title: 'T', url: 'https://example.com', domain: 'example.com', snippet: 'S' }],
      history: [
        { role: 'assistant', text: 'valid-1' },
        { role: 'user', text: '   ' },
        { role: 'assistant', text: '' },
        { role: 'user', text: 'valid-2' },
      ],
    }), res)
    assert.equal(res.statusCode, 200)
    // 原始问题(user) + 2 条非空 history + 追问(user) = 4 条；空白条目不得发给模型
    assert.equal(capturedMessages.length, 4)
    assert.equal(capturedMessages[1].role, 'assistant')
    assert.equal(capturedMessages[1].content[0].text, 'valid-1')
    assert.equal(capturedMessages[2].role, 'user')
    assert.equal(capturedMessages[2].content[0].text, 'valid-2')
  } finally {
    okHandler.dispose()
  }

  // llm.stream 同步/异步抛错时，错误信息仍应保留真实 provider/model 而非 unknown
  const errCtx = {
    get(name) {
      if (name === 'agentDefaultModel') return { currentSelection: () => ({ provider: 'deepseek', model: 'deepseek-chat' }) }
      if (name === 'llm') {
        return {
          async *stream() {
            throw new Error('simulated transport crash')
          },
        }
      }
      return undefined
    },
  }
  const errHandler = createWorkbenchHandler(errCtx, {}, () => ({}))
  try {
    const res = mockRes()
    await errHandler(mockReq('POST', '/argo/api/followup', {
      query: 'test',
      mode: 'general',
      question: 'q?',
      cards: [{ index: 1, title: 'T', url: 'https://example.com', domain: 'example.com', snippet: 'S' }],
    }), res)
    assert.ok(res.text().includes('deepseek/deepseek-chat'), `抛错分支不应把模型名丢成 unknown，实得: ${res.text()}`)
    assert.ok(res.text().includes('simulated transport crash'))
  } finally {
    errHandler.dispose()
  }
})

test('workbench /stream sends cards before evidence and reuses cached evidence on repeat', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-stream-'))
  const logFile = join(dir, 'calls.log')
  const fakeBin = join(dir, 'fake-argo')
  writeFileSync(fakeBin, [
    '#!/bin/sh',
    `printf '%s\\n' "$1" >> "${logFile}"`,
    'if [ "$1" = "evidence" ]; then cat >/dev/null 2>&1; fi',
    'case "$1" in',
    `  search) printf '%s\\n' '{"query":"q","engine":"mock","results":[{"title":"Mock title","url":"https://example.com/a","snippet":"mock snippet","source":"mock"}]}' ;;`,
    `  evidence) printf '%s\\n' '{"summary":"mock-evidence","results":[]}' ;;`,
    `  *) printf '%s\\n' '{}' ;;`,
    'esac',
  ].join('\n') + '\n', 'utf8')
  chmodSync(fakeBin, 0o755)
  const prevBin = process.env.ARGO_BIN
  const prevState = process.env.ARGO_STATE_DIR
  const prevLegacy = process.env.ARGO_LEGACY_WATCHES_FILE
  process.env.ARGO_BIN = fakeBin
  process.env.ARGO_STATE_DIR = join(dir, 'state')
  process.env.ARGO_LEGACY_WATCHES_FILE = join(dir, 'legacy-watches.json')
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  const url = '/argo/api/stream?q=workbench%20first%20paint%20latency%20check&mode=general&depth=search&domain=general&scope=web&refresh=0'
  const eventsOf = (res) => [...res.text().matchAll(/^event: (.+)$/gm)].map(m => m[1].trim())
  const callsOf = () => readFileSync(logFile, 'utf8').trim().split('\n')
  try {
    const first = mockRes()
    await handler(mockReq('GET', url), first)
    const events1 = eventsOf(first)
    const cards1 = events1.indexOf('cards')
    const evidence1 = events1.indexOf('evidence')
    assert.ok(cards1 >= 0, `first response should include cards: ${events1.join(',')}`)
    assert.ok(evidence1 > cards1, `cards must arrive before evidence: ${events1.join(',')}`)
    assert.equal(events1.filter(e => e === 'cards').length, 2, `expected early and scored cards: ${events1.join(',')}`)
    assert.equal(callsOf().filter(c => c === 'evidence').length, 1, 'first request should score evidence once')

    const second = mockRes()
    await handler(mockReq('GET', url), second)
    const events2 = eventsOf(second)
    assert.ok(events2.includes('cards') && events2.includes('evidence'), events2.join(','))
    assert.equal(callsOf().filter(c => c === 'evidence').length, 1, 'cache hit must not rerun evidence scoring')
  } finally {
    handler.dispose()
    if (prevBin === undefined) delete process.env.ARGO_BIN; else process.env.ARGO_BIN = prevBin
    if (prevState === undefined) delete process.env.ARGO_STATE_DIR; else process.env.ARGO_STATE_DIR = prevState
    if (prevLegacy === undefined) delete process.env.ARGO_LEGACY_WATCHES_FILE; else process.env.ARGO_LEGACY_WATCHES_FILE = prevLegacy
    rmSync(dir, { recursive: true, force: true })
  }
})

test('workbench /stream forwards domainPack intent and honors ARGO_NO_CACHE=y', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-intent-'))
  const argsLog = join(dir, 'args.log')
  const fakeBin = join(dir, 'fake-argo')
  writeFileSync(fakeBin, [
    '#!/bin/sh',
    `printf '%s\\n' "$*" >> "${argsLog}"`,
    'if [ "$1" = "evidence" ]; then cat >/dev/null 2>&1; fi',
    'case "$1" in',
    `  search) printf '%s\\n' '{"query":"q","engine":"mock","results":[{"title":"Paper","url":"https://arxiv.org/abs/1706.03762","snippet":"attention","source":"arxiv"}]}' ;;`,
    `  evidence) printf '%s\\n' '{"summary":"ok","results":[]}' ;;`,
    `  *) printf '%s\\n' '{}' ;;`,
    'esac',
  ].join('\n') + '\n', 'utf8')
  chmodSync(fakeBin, 0o755)
  const prevBin = process.env.ARGO_BIN
  const prevState = process.env.ARGO_STATE_DIR
  const prevNoCache = process.env.ARGO_NO_CACHE
  process.env.ARGO_BIN = fakeBin
  process.env.ARGO_STATE_DIR = join(dir, 'state')
  process.env.ARGO_NO_CACHE = 'y'
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  const url = '/argo/api/stream?q=attention%20transformer&mode=general&depth=search&domain=academic&scope=web&refresh=0'
  try {
    const r1 = mockRes()
    await handler(mockReq('GET', url), r1)
    const r2 = mockRes()
    await handler(mockReq('GET', url), r2)
    const lines = readFileSync(argsLog, 'utf8').trim().split('\n').filter(l => l.startsWith('search '))
    assert.equal(lines.length, 2, `ARGO_NO_CACHE=y must bypass 5m workbench cache, got: ${lines.length}`)
    assert.ok(lines[0].includes('--intent academic'), `academic domainPack intent must reach argo search CLI, got: ${lines[0]}`)
  } finally {
    handler.dispose()
    if (prevBin === undefined) delete process.env.ARGO_BIN; else process.env.ARGO_BIN = prevBin
    if (prevState === undefined) delete process.env.ARGO_STATE_DIR; else process.env.ARGO_STATE_DIR = prevState
    if (prevNoCache === undefined) delete process.env.ARGO_NO_CACHE; else process.env.ARGO_NO_CACHE = prevNoCache
    rmSync(dir, { recursive: true, force: true })
  }
})

test('workbench socialSupplement preserves --intent social over domainPack intent and gate catches bad [99] citation', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-social-'))
  const argsLog = join(dir, 'args.log')
  const fakeBin = join(dir, 'fake-argo')
  writeFileSync(fakeBin, [
    '#!/bin/sh',
    `printf '%s\\n' "$*" >> "${argsLog}"`,
    'if [ "$1" = "evidence" ]; then cat >/dev/null 2>&1; fi',
    'case "$1" in',
    `  search) printf '%s\\n' '{"query":"q","engine":"mock","results":[{"title":"Post","url":"https://example.org/p1","snippet":"discussion","source":"reddit"}]}' ;;`,
    `  evidence) printf '%s\\n' '{"summary":"ok","results":[]}' ;;`,
    `  *) printf '%s\\n' '{}' ;;`,
    'esac',
  ].join('\n') + '\n', 'utf8')
  chmodSync(fakeBin, 0o755)
  const prevBin = process.env.ARGO_BIN
  const prevState = process.env.ARGO_STATE_DIR
  process.env.ARGO_BIN = fakeBin
  process.env.ARGO_STATE_DIR = join(dir, 'state')
  const handler = createWorkbenchHandler({}, {}, () => ({}))
  try {
    const r = mockRes()
    await handler(mockReq('GET', '/argo/api/stream?q=LLM%20scaling%20analysis&mode=hotspot&depth=search&domain=academic&scope=web&refresh=1'), r)
    const lines = readFileSync(argsLog, 'utf8').trim().split('\n').filter(l => l.startsWith('search '))
    assert.ok(lines.some(l => l.includes('--intent social')), `socialSupplement must keep --intent social, got: ${lines.join(' | ')}`)

    const { evaluateGates } = await import('../dsh/wide-research.js')
    const normBad = '结论引用了不存在的来源 [99]。'.replace(/\[(\d+)\]/g, '[S$1]')
    const badGate = evaluateGates({
      answer: normBad,
      sources: [
        { key: 'S1', url: 'https://a.example/1', title: 'A', domain: 'a.example' },
        { key: 'S2', url: 'https://b.example/2', title: 'B', domain: 'b.example' },
        { key: 'S3', url: 'https://c.example/3', title: 'C', domain: 'c.example' },
      ],
      tracks: [{ id: 't1', title: 'T1' }],
      warnings: [],
      stats: { total: 1, completed: 1, failed: 0 },
    })
    assert.equal(badGate.passed, false)
    assert.ok((badGate.failedGates || badGate.failures || []).some(f => /citation|S99|引用/i.test(JSON.stringify(f))))
  } finally {
    handler.dispose()
    if (prevBin === undefined) delete process.env.ARGO_BIN; else process.env.ARGO_BIN = prevBin
    if (prevState === undefined) delete process.env.ARGO_STATE_DIR; else process.env.ARGO_STATE_DIR = prevState
    rmSync(dir, { recursive: true, force: true })
  }
})

test('workbench gate normalizes only 1-2 digit citation markers', async () => {
  const { evaluateGates } = await import('../dsh/wide-research.js')
  const { normalizeGateAnswer } = await import('../dsh/workbench.js')
  // 年份方括号 [2024] 不是引用号：只归一 1-2 位数字后不得被当成悬空 S2024
  const normalized = normalizeGateAnswer('根据 [2024] 年数据，结论如下 [1]。')
  assert.equal(normalized, '根据 [2024] 年数据，结论如下 [S1]。')
  const gate = evaluateGates({
    answer: normalized,
    sources: [{ key: 'S1', url: 'https://a.example/1', title: 'A', domain: 'a.example', claim: 'x', excerpt: 'x', confidence: 'high' }],
    tracks: [],
    stats: { sourceCount: 1, completedTracks: 1, failedTracks: 0 },
  })
  assert.equal(gate.passed, true, JSON.stringify(gate.failures))
  assert.ok(!JSON.stringify(gate.failures).includes('S2024'))
})

test('workbench local scope wide stream emits gate with one completed track', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-local-gate-'))
  const fakeBin = join(dir, 'fake-argo')
  writeFileSync(fakeBin, [
    '#!/bin/sh',
    'case "$1" in',
    `  seek) printf '%s\\n' '{"matches":[{"path":"/tmp/demo.md","snippet":"local evidence about scaling"}]}' ;;`,
    `  *) printf '%s\\n' '{}' ;;`,
    'esac',
  ].join('\n') + '\n', 'utf8')
  chmodSync(fakeBin, 0o755)
  const prevBin = process.env.ARGO_BIN
  const prevState = process.env.ARGO_STATE_DIR
  process.env.ARGO_BIN = fakeBin
  process.env.ARGO_STATE_DIR = join(dir, 'state')
  const handler = createWorkbenchHandler({ localSearchPath: dir }, {}, () => ({}))
  try {
    const res = mockRes()
    await handler(mockReq('GET', '/argo/api/stream?q=local%20scaling&mode=general&depth=wide&domain=general&scope=local&refresh=1'), res)
    const text = res.text()
    const gateBlock = text.split('\n\n').find(block => block.startsWith('event: gate'))
    assert.ok(gateBlock, `local scope wide stream must emit gate, got events: ${[...text.matchAll(/^event: (.+)$/gm)].map(m => m[1]).join(',')}`)
    const dataLine = gateBlock.split('\n').find(line => line.startsWith('data: '))
    const gate = JSON.parse(dataLine.slice(6))
    assert.equal(gate.passed, true, JSON.stringify(gate.failures))
    assert.ok(!gate.failures.some(f => f.id === 'no_completed_tracks'), JSON.stringify(gate.failures))
  } finally {
    handler.dispose()
    if (prevBin === undefined) delete process.env.ARGO_BIN; else process.env.ARGO_BIN = prevBin
    if (prevState === undefined) delete process.env.ARGO_STATE_DIR; else process.env.ARGO_STATE_DIR = prevState
    rmSync(dir, { recursive: true, force: true })
  }
})
