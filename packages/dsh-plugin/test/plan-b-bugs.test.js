import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import {
  acquireMcp,
  createMcpConnection,
  dropFromPool,
  makeNativeTool,
  mcpPool,
} from '../dsh/runner.js'
import { getMcpPoolStats } from '../dsh/diagnostics.js'
import { quorumBoundedMap } from '../dsh/wide-research-scheduler.js'
import { apply, getPluginHandle } from '../dsh/index.js'

test('quorumBoundedMap does not count failed tracks toward quorum cutoff', async () => {
  const items = [
    { id: 'fail-1', title: 'F1', question: 'q1' },
    { id: 'fail-2', title: 'F2', question: 'q2' },
    { id: 'fail-3', title: 'F3', question: 'q3' },
    { id: 'slow-ok', title: 'OK', question: 'q4' },
  ]
  const out = await quorumBoundedMap(
    items,
    4,
    async (item, _idx, signal) => {
      if (item.id.startsWith('fail-')) {
        throw new Error('upstream boom')
      }
      await new Promise((res, rej) => {
        const t = setTimeout(res, 120)
        signal.addEventListener('abort', () => { clearTimeout(t); rej(new Error('aborted')) }, { once: true })
      })
      return { track: item, status: 'ok', findings: ['good'] }
    },
    { graceMs: 25, quorumRatio: 0.75 },
  )
  const slow = out.find((r) => r.track.id === 'slow-ok')
  assert.equal(slow.status, 'ok', `健康慢轨被失败轨触发的 straggler_cutoff 误杀: ${JSON.stringify(slow)}`)
})

test('quorumBoundedMap cuts pending tracks once quorum is unreachable instead of hanging', async () => {
  // 失败轨不计入 quorum 后，grace 定时器只在成功数达标时才装：多数轨快速失败 +
  // 少数轨悬决时它永远不会触发，改前没有任何兜底截止，只能等宿主超时
  // （2026-12-25 实测 6 轨 5 败 1 悬决，600ms 仍不返回）。
  const items = Array.from({ length: 6 }, (_, i) => ({ id: i < 5 ? `fail-${i}` : 'hang', title: `T${i}`, question: 'q' }))
  const out = await Promise.race([
    quorumBoundedMap(items, 6, async (item, _idx, signal) => {
      if (item.id !== 'hang') throw new Error('upstream boom')
      await new Promise((_res, rej) => { signal.addEventListener('abort', () => { rej(new Error('aborted')) }, { once: true }) })
    }, { graceMs: 25, quorumRatio: 0.75, maxPendingMs: 60 }),
    new Promise((resolve) => setTimeout(() => resolve('TIMEOUT'), 1500)),
  ])
  assert.notEqual(out, 'TIMEOUT', 'quorum 已不可达仍不返回：悬决轨没有任何兜底截止')
  assert.equal(out.filter((r) => r.status === 'failed').length, 5)
  const hang = out.find((r) => r.track.id === 'hang')
  assert.equal(hang.status, 'cancelled_no_quorum', JSON.stringify(hang))
  assert.match(hang.error, /quorum unreachable/)
})

test('quorumBoundedMap never arms the unreachable cutoff while quorum is still reachable', async () => {
  // 可达期间不得装绝对上限：即便 maxPendingMs 比轨道耗时还短，慢而健康的轨道也要完整跑完。
  const items = Array.from({ length: 4 }, (_, i) => ({ id: `ok-${i}`, title: `T${i}`, question: 'q' }))
  const out = await quorumBoundedMap(items, 4, async (item) => {
    await new Promise((resolve) => setTimeout(resolve, 80))
    return { track: item, status: 'ok', findings: [] }
  }, { graceMs: 25, quorumRatio: 0.75, maxPendingMs: 30 })
  assert.deepEqual(out.map((r) => r.status), ['ok', 'ok', 'ok', 'ok'])
})

test('makeNativeTool dynamically re-evaluates mcpToolExposed on config.argoEnv change', async () => {
  const config = { argoEnv: [], nativeTimeoutMs: 5000, nativeMaxChars: 4000 }
  let mcpCalls = 0
  let spawnCalls = 0
  // 不传 deps.mcpCall（保持走 mcpToolExposed 判定），通过全局 runner 逻辑验证动态性：
  // 直接验证 mcpToolExposed 随 config.argoEnv 热更新从 false 变 true，以及 hasProcess 暴露。
  const { mcpToolExposed } = await import('../dsh/runner.js')
  assert.equal(mcpToolExposed(config, 'argo_code'), false)
  const tool = makeNativeTool(config, 'argo_code', {
    run: async () => { spawnCalls += 1; return JSON.stringify({ via: 'spawn' }) },
  })
  await tool.execute({ query: 'abc' }, {})
  assert.equal(spawnCalls, 1)

  config.argoEnv = ['ARGO_MCP_TOOLS=all']
  assert.equal(mcpToolExposed(config, 'argo_code'), true)

  const toolDyn = makeNativeTool(config, 'argo_code', {
    run: async () => { spawnCalls += 1; return JSON.stringify({ via: 'spawn' }) },
    mcpCall: async () => { mcpCalls += 1; return JSON.stringify({ via: 'mcp' }) },
  })
  await toolDyn.execute({ query: 'abc' }, {})
  assert.equal(mcpCalls, 1)

  // 验证 conn 暴露 hasProcess() 以供 diagnostics 读取
  const conn = createMcpConnection({ command: process.execPath, args: ['-e', 'setTimeout(()=>{}, 5000)'], idleMs: 0 })
  assert.equal(typeof conn.hasProcess, 'function', 'conn 必须暴露 hasProcess() 以供 diagnostics 读取')
  assert.equal(conn.hasProcess(), false)
  conn.close()
})

test('index.js ctx.tools.guard enforces childToolAllow and childToolDeny for tracked workers', async () => {
  const guards = []
  let registeredWide = null
  const ctx = {
    tools: {
      register: (tool) => { if (tool?.name === 'wide_research') registeredWide = tool; return () => {} },
      guard: (fn) => { guards.push(fn) },
    },
    subagents: {
      startActivation: async () => ({
        agentId: 'worker-1',
        wait: async () => ({ text: JSON.stringify({ trackId: 't1', summary: 's', findings: [], sources: [], disagreements: [], gaps: [] }) }),
      }),
    },
    effect: () => {},
    get: () => undefined,
  }
  apply(ctx, {
    searchProviderEnabled: false,
    fetchProviderEnabled: false,
    nativeTools: [],
    childToolAllow: ['argo_search', 'argo_fetch'],
    childToolDeny: ['bash'],
  })
  const handle = getPluginHandle(ctx)
  assert.ok(guards.length >= 1, '应注册 ctx.tools.guard')
  assert.ok(registeredWide, '应注册 wide_research')
  const guard = guards[0]
  // 非子 worker 调用应放行
  assert.equal(guard({ name: 'bash', agent: { id: 'main-agent' } }), undefined)
  // 必须对「受追踪」的子代理求值，否则名单逻辑根本没被执行到（原用例只断言非子代理放行）。
  handle.childIds.add('worker-1')
  const asWorker = (name) => guard({ name, agent: { id: 'worker-1' } })
  assert.equal(asWorker('argo_search'), undefined, 'allow 名单内的工具应放行')
  assert.match(String(asWorker('web_search')), /not in childToolAllow/, 'allow 名单外的工具应拒绝')
  assert.match(String(asWorker('bash')), /denied by childToolDeny/, 'deny 名单优先于放行')
  assert.match(String(asWorker('wide_research')), /not available inside a research worker/, 'worker 内不得再调 wide_research')
})

test('guard always lets tracked workers call the host structured_output delivery tool', () => {
  // 宿主对带 outputSchema 的子代理挂载 structured_output，且「只有该工具调用才算结果」；
  // 2026-12-25 实测默认配置下 guard 返回 DENY，agent 模式四个阶段的子代理都无法交付。
  for (const providedConfig of [
    { searchProviderEnabled: false, fetchProviderEnabled: false, nativeTools: [] }, // 默认 childToolAllow
    { searchProviderEnabled: false, fetchProviderEnabled: false, nativeTools: [], childToolAllow: [] }, // 空名单=只按 deny
    { searchProviderEnabled: false, fetchProviderEnabled: false, nativeTools: [], childToolAllow: ['argo_search'], childToolDeny: ['structured_output'] },
  ]) {
    const guards = []
    const ctx = {
      tools: { register: () => () => {}, guard: (fn) => { guards.push(fn) } },
      subagents: { startActivation: async () => ({ agentId: 'w', wait: async () => ({ text: '{}' }) }) },
      effect: () => {},
      get: () => undefined,
    }
    apply(ctx, providedConfig)
    const handle = getPluginHandle(ctx)
    handle.childIds.add('w')
    const verdict = guards[0]({ name: 'structured_output', agent: { id: 'w' } })
    assert.equal(verdict, undefined, `structured_output 被 guard 拦截: ${verdict}（config=${JSON.stringify(providedConfig)}）`)
  }
})

test('acquireMcp aborting caller on shared connection does not kill sibling inflight request', async () => {
  mcpPool.length = 0
  let closed = false
  let claims = 1
  const fakeConn = {
    configKey: undefined,
    initialize: () => new Promise((res) => setTimeout(() => res({ ok: true }), 80)),
    claim: () => { claims += 1 },
    release: () => { if (claims > 0) claims -= 1 },
    load: () => claims,
    close: () => { closed = true },
    dispose: () => { closed = true },
  }
  mcpPool.push(fakeConn)
  const ctrl = new AbortController()
  const p = acquireMcp({ command: 'x', args: ['y'], max: 1, initMs: 500 }, ctrl.signal)
  setTimeout(() => ctrl.abort(), 15)
  await assert.rejects(p, /abort/i)
  assert.equal(closed, false, '中止共享连接上的单个请求不应 close 仍在使用的连接')
  dropFromPool(fakeConn)
})
