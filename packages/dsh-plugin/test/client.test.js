import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { NATIVE_TOOLS } from '../dsh/native-tools.mjs'
import { ARGO_ENV_SPECS, resolveArgoEnv } from '../dsh/specs.js'
import { DEFAULTS } from '../dsh/runner.js'

/** 在最小沙箱里执行 lazy-CJS bundle，返回 ModuleLoader 收到的定义。 */
function loadBundle({ window: extraWindow, ...globals } = {}) {
  let definition
  const sandbox = {
    window: { __ModuleLoader__: { load: (value) => { definition = value } }, ...extraWindow },
    URL,
    console,
    ...globals,
  }
  sandbox.globalThis = sandbox
  vm.runInNewContext(readFileSync(new URL('../dsh/client.js', import.meta.url), 'utf8'), sandbox)
  return definition
}

function factory(definition) {
  const React = {
    createElement: () => null,
    useState: () => [undefined, () => {}],
    useEffect: () => {},
    useRef: () => ({ current: new Set() }),
  }
  return definition.factory((id) => {
    if (id === 'react') return React
    throw new Error(`unexpected require: ${id}`)
  })
}

/** 带状态的 React 替身：单次渲染口径，足够驱动 ArgoPanel 完整执行一遍。
 *  register 测试用无状态 factory（只要模块能加载）；渲染测试要真跑组件函数，
 *  所以 useState/useRef 按调用序记进 hooks，测试可预置 tab 再渲染。 */
function statefulReact() {
  const hooks = []
  let idx = 0
  const react = {
    createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
    useState: (init) => {
      const i = idx++
      if (!(i in hooks)) hooks[i] = typeof init === 'function' ? init() : init
      return [hooks[i], (v) => { hooks[i] = typeof v === 'function' ? v(hooks[i]) : v }]
    },
    useEffect: () => {},
    useRef: (init) => {
      const i = idx++
      if (!(i in hooks)) hooks[i] = { current: init }
      return hooks[i]
    },
  }
  return { react, hooks, reset: () => { idx = 0 } }
}

test('client bundle: registers both settings seats for the wide-research namespace', () => {
  const definition = loadBundle()
  assert.equal(definition.id, '@taxueseek/argo-dsh')
  const mod = factory(definition)
  assert.equal(JSON.stringify(mod.inject), JSON.stringify(['slots']))
  assert.equal(typeof mod.ArgoPanel, 'function')

  const registered = []
  let served = 0
  const form = {
    getSnapshot: () => ({ status: 'ready', value: {}, writable: true }),
    subscribe: () => () => {},
    set: async () => true,
    mutate: async () => true,
  }
  const ctx = {
    configForms: {
      get: (namespace) => {
        assert.equal(namespace, 'wide-research')
        return form
      },
      whileServed: (namespaces, register) => {
        served += 1
        assert.equal(JSON.stringify(namespaces), JSON.stringify(['wide-research']))
        return register(new Set(namespaces))
      },
    },
    slots: {
      inject: (_name, register) => register(),
      register: (options, component) => {
        registered.push({ options, component })
        return () => {}
      },
    },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    remote: { credentials: {}, $on: () => () => {} },
    effect: (callback) => {
      const off = callback()
      if (typeof off === 'function') off()
    },
  }

  mod.apply(ctx)

  assert.equal(served, 1)
  assert.deepEqual(
    registered.map((entry) => entry.options.name).sort(),
    ['plugins.detail.actions', 'plugins.detail.section', 'settings.section'],
  )
  const settingsSeats = registered.filter((entry) => entry.options.name !== 'plugins.detail.actions')
  for (const entry of settingsSeats) {
    assert.equal(entry.options.id, 'argo')
    assert.equal(entry.options.order, entry.options.name === 'settings.section' ? 26 : 100)
    assert.equal(typeof entry.component, 'function')
    const injected = entry.options.inject()
    assert.equal(injected.hooks.argoForm, form)
    assert.equal(typeof injected.set, 'function')
    assert.equal(typeof injected.mutate, 'function')
    assert.equal(typeof injected.openWorkbench, 'function')
    assert.equal(typeof injected.openBundleDetails, 'function')
    assert.equal(typeof injected.checkUpdate, 'function')
  }
  const actionSeat = registered.find((entry) => entry.options.name === 'plugins.detail.actions')
  assert.equal(actionSeat.options.id, 'argo-dsh-github')
  assert.equal(typeof actionSeat.component, 'function')
})

for (const delayed of [false, true]) {
  test(`lazy entries respect both switches with ${delayed ? 'late' : 'ready'} configForms`, () => {
    const slots = new Map(), listeners = new Map(), subscribers = new Set()
    let value = { selectionPill: false, sidebarEntry: false }
    const form = {
      getSnapshot: () => ({ status: 'ready', value }),
      subscribe(fn) { subscribers.add(fn); return () => subscribers.delete(fn) },
    }
    const forms = { get: name => name === 'wide-research' ? form : undefined, whileServed: (_ns, register) => register(new Set(['wide-research'])) }
    let available = !delayed, onForms
    const definition = loadBundle({
      window: {
        innerWidth: 800,
        getSelection: () => ({
          toString: () => 'Argo', rangeCount: 1,
          getRangeAt: () => ({ getBoundingClientRect: () => ({ top: 60, left: 20, width: 40, height: 16 }) }),
        }),
      },
      document: {
        addEventListener: (name, fn) => listeners.set(name, fn),
        removeEventListener: name => listeners.delete(name),
      },
      setTimeout: fn => fn(), Element: class {},
    })
    const { react, reset } = statefulReact()
    const cleanups = []
    const originalUseEffect = react.useEffect
    react.useEffect = fn => cleanups.push(fn())
    const mod = definition.factory(() => react)
    const ctx = {
      // Cordis 只允许注入的作用域直接访问服务属性，外层 ctx 读 configForms 必须抛错。
      get configForms() { throw new Error('cannot get property "configForms" without inject') },
      get: name => name === 'configForms' && available ? forms : undefined,
      inject(names, fn) {
        if (names.length === 1 && names[0] === 'configForms') {
          onForms = () => cleanups.push(fn({ configForms: forms, effect: cb => cleanups.push(cb()) }))
          if (available) onForms()
          return
        }
        // mountSettings 的三服务注入：scope 含已注入属性
        fn({ configForms: forms, remote: {}, effect: cb => cleanups.push(cb()) })
      },
      slots: {
        inject: (_, fn) => fn(),
        register({ name }, component) { slots.set(name, component); return () => slots.delete(name) },
      },
      effect: fn => cleanups.push(fn()),
    }
    // effect 回调需返回 cleanup；syncSidebar 自身是无参函数
    try { mod.apply(ctx) } finally { react.useEffect = originalUseEffect }
    if (delayed) {
      assert.ok(slots.has('sidebar.panellist'), '延迟场景未提供 configForms 前应回退默认开启侧栏')
      available = true
      onForms()
    }
    assert.ok(slots.has('main'))
    const pill = slots.get('shell.overlay')
    pill()
    react.useEffect = () => {}
    for (const [selectionPill, sidebarEntry] of [[false, false], [true, false], [false, true], [true, true], [false, false]]) {
      value = { selectionPill, sidebarEntry }
      for (const fn of subscribers) fn()
      assert.equal(slots.has('sidebar.panellist'), sidebarEntry, `sidebarEntry=${sidebarEntry} 应控制侧栏`)
      listeners.get('mouseup')()
      reset()
      assert.equal(Boolean(pill()), selectionPill, `selectionPill=${selectionPill} 应控制划词浮层`)
    }
    for (const off of cleanups.reverse()) off?.()
  })
}

test('client TOOLS mirror native-tools.mjs (drift gate)', () => {
  // 面板工具表是 native-tools.mjs（mcp_tools.py 生成产物）的手工镜像：argo
  // 增删工具时两边必须同步，否则面板会给出不存在的勾选或漏掉新工具。
  // 注意 [...mod.TOOLS]：client.js 跑在 vm 沙箱里，其数组带沙箱的
  // Array.prototype，直接 map/deepStrictEqual 会因原型不同假红。
  const mod = factory(loadBundle())
  const specNames = Object.keys(NATIVE_TOOLS).sort()
  const toolIds = [...mod.TOOLS].map((tool) => tool.id).sort()
  assert.deepEqual(toolIds, specNames, '面板 TOOLS 与原生工具规格表漂移，请同步两边')
  const groupIds = new Set([...mod.TOOL_GROUPS].map((grp) => grp.id))
  for (const tool of mod.TOOLS) {
    assert.ok(tool.zh && tool.en, `tool ${tool.id} 缺双语标签`)
    assert.ok(groupIds.has(tool.group), `tool ${tool.id} 分组非法: ${tool.group}`)
  }
})

test('client ENGINE_TOGGLES mirror ARGO_ENV_SPECS (drift gate)', () => {
  // 面板引擎开关与 specs.js 白名单同一份名单：名字、双语标签、数值域都要对得上。
  const mod = factory(loadBundle())
  const specNames = ARGO_ENV_SPECS.map((spec) => spec.name).sort()
  const toggleNames = [...mod.ENGINE_TOGGLES].map((spec) => spec.name).sort()
  assert.deepEqual(toggleNames, specNames, '面板 ENGINE_TOGGLES 与 specs.js ARGO_ENV_SPECS 漂移，请同步两边')
  const specByName = new Map(ARGO_ENV_SPECS.map((spec) => [spec.name, spec]))
  for (const toggle of mod.ENGINE_TOGGLES) {
    const spec = specByName.get(toggle.name)
    assert.equal(toggle.kind, spec.kind, `${toggle.name} kind 不一致`)
    assert.equal(toggle.group, spec.group, `${toggle.name} group 不一致`)
    assert.equal(toggle.invert, spec.invert, `${toggle.name} invert 不一致`)
    assert.equal(toggle.def, spec.def, `${toggle.name} 默认值不一致`)
    assert.ok(toggle.zh && toggle.en && toggle.hintZh && toggle.hintEn, `${toggle.name} 缺双语文案`)
    if (toggle.kind === 'num') {
      assert.ok(toggle.min <= toggle.max, `${toggle.name} min>max`)
      assert.ok(toggle.def >= toggle.min && toggle.def <= toggle.max, `${toggle.name} 默认值越界`)
    }
  }
})

test('Grok switches expose only non-secret options and both explicit engines share the credential refs', () => {
  const mod = factory(loadBundle())
  const options = ARGO_ENV_SPECS.filter(s => s.name.startsWith('ARGO_GROK_'))
  assert.deepEqual(Object.fromEntries(options.map(s => [s.name, s.def])), {
    ARGO_GROK_BASE_URL: 'https://api.x.ai/v1', ARGO_GROK_MODEL: 'grok-4.7',
    ARGO_GROK_MAX_TURNS: 2, ARGO_GROK_TIMEOUT: 60,
    ARGO_GROK_IMAGE_UNDERSTANDING: false, ARGO_GROK_VIDEO_UNDERSTANDING: false,
  })
  for (const ref of ['XAI_API_KEY', 'ARGO_GROK_API_KEY']) {
    assert.ok(DEFAULTS.keyRefs.includes(ref))
    assert.deepEqual([...mod.KEYS.find(k => k.ref === ref).engines].sort(), ['grok_web', 'grok_x'])
  }
})

test('cache switch defaults to cache enabled and never inverts', () => {
  const spec = ARGO_ENV_SPECS.find((s) => s.name === 'ARGO_NO_CACHE')
  assert.ok(spec, 'ARGO_NO_CACHE 不在白名单')
  assert.equal(spec.def, false, '缓存默认必须是开（NO_CACHE 默认 0）')
  assert.match(spec.zh, /测试模式/, '缓存开关文案应说明这是测试模式')
  assert.equal(spec.invert, undefined, '负向开关不再用 invert 反转')
  assert.deepEqual(ARGO_ENV_SPECS.filter((s) => s.invert).map((s) => s.name), [],
    '任何开关都不应再依赖 invert：文案与 env 必须同向')
})

test('paid quota switches distinguish daily and monthly limits', () => {
  const byName = new Map(ARGO_ENV_SPECS.map((s) => [s.name, s]))
  const daily = ['ARGO_QUOTA_ANYSEARCH_LIMIT', 'ARGO_QUOTA_ZHIHU_LIMIT']
  const monthly = ['ARGO_QUOTA_YUANBAO_LIMIT', 'ARGO_QUOTA_TAVILY_LIMIT']
  for (const name of daily) {
    const spec = byName.get(name)
    assert.ok(spec, `${name} 不在白名单`)
    assert.match(spec.zh, /每日/, `${name} 的文案必须写明按日`)
  }
  for (const name of monthly) {
    const spec = byName.get(name)
    assert.ok(spec, `${name} 不在白名单`)
    assert.match(spec.zh, /每月/, `${name} 的文案必须写明按月`)
  }
  for (const name of [...daily, ...monthly]) {
    const spec = byName.get(name)
    assert.equal(spec.kind, 'num', `${name} 必须是数字`)
    assert.equal(spec.group, 'paid', `${name} 应归入付费搜索组`)
    assert.equal(spec.min, 0, `${name} 允许 0=不限制`)
  }
  assert.equal(byName.get('ARGO_QUOTA_YUANBAO_LIMIT').def, 2000,
    '元宝默认 2000/月')
  // 博查按量付费：不应再有固定次数项（2026-10-22 用户更正）
  assert.equal(byName.has('ARGO_QUOTA_BOCHA_LIMIT'), false,
    '博查按量付费，不应暴露次数上限')
})

test('Exa uses a monthly USD budget, not a call count', () => {
  const byName = new Map(ARGO_ENV_SPECS.map((s) => [s.name, s]))
  const exa = byName.get('ARGO_BUDGET_EXA')
  assert.ok(exa, 'ARGO_BUDGET_EXA 不在白名单')
  assert.equal(exa.kind, 'num')
  assert.equal(exa.group, 'paid')
  assert.equal(exa.def, 10, 'Exa 默认 $10/月')
  assert.match(exa.zh, /美元|USD/)
  assert.equal(byName.has('ARGO_QUOTA_EXA_LIMIT'), false,
    'Exa 是金额额度，不应再暴露成次数上限')
})

test('keys tab exposes the Yuanbao credential ref and bilingual labels', () => {
  // KEYS 是面板「密钥」页的清单（由 sync_backends.py 从引擎声明派生）；
  // 直接断言导出的 mod.KEYS，避免引号风格变化让正则误打中 CORE_ENGINES。
  const definition = loadBundle()
  const { react } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error('unexpected require: ' + id)
  })
  assert.ok(Array.isArray(mod.KEYS) && mod.KEYS.length >= 25, 'mod.KEYS 应导出完整密钥清单')
  const yb = mod.KEYS.find((k) => k.ref === 'ARGO_YUANBAO_API_KEY')
  assert.ok(yb, '密钥页缺腾讯元宝 ARGO_YUANBAO_API_KEY')
  for (const k of mod.KEYS) {
    assert.ok(typeof k.label === 'string' && k.label.length > 0, `${k.ref} 缺中文 label`)
    assert.ok(typeof k.en === 'string' && k.en.length > 0, `${k.ref} 缺英文 en 标签`)
  }
  // issue #41 收口：DEFAULTS.keyRefs 必须与 KEYS 派生清单同源——新装即全量
  // 转发，而不是硬编码单条让其余凭证全靠用户进面板手动加。
  assert.deepEqual(
    new Set(DEFAULTS.keyRefs), new Set(mod.KEYS.map((k) => k.ref)),
    'DEFAULTS.keyRefs 与 KEYS 派生清单不同源（跑 python3 scripts/sync_backends.py 重新派生）')
})

test('ArgoPanel renders every tab without undefined references', () => {
  // node --check 只查语法，查不出渲染路径里的未定义引用；注册测试又不跑组件。
  // 这里用带状态的 React 替身把六个 tab 各完整渲染一遍：任何 tab 的渲染函数
  // 抛错（拼错变量、漏定义助手）都会在这里红，而不是等用户在浏览器里点开。
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const value = {
    nativeTools: ['argo_search', 'argo_fetch'],
    keyRefs: ['DEEPSEEK_API_KEY'],
    argoEnv: ['ARGO_NO_CACHE=1', 'ARGO_PROXY=http://127.0.0.1:7890', 'ARGO_MINHASH_THRESHOLD=0.9'],
    searchProviderEnabled: true,
    fetchProviderEnabled: true,
    searchCommand: 'python3',
    searchArgs: ['mcp_server.py'],
  }
  const props = {
    useArgoForm: (select) => select({ status: 'ready', writable: true, value }),
    set: async () => true,
    mutate: async () => true,
    credentials: {
      describe: async () => ({ ok: true, value: { DEEPSEEK_API_KEY: { configured: true, writable: true, source: 'env' } } }),
      set: async () => ({ ok: true }),
      unset: async () => ({ ok: true }),
    },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    view: 'page',
  }
  for (const tab of ['dashboard', 'access', 'tools', 'engines', 'keys', 'research', 'advanced']) {
    reset()
    hooks.length = 0
    hooks[1] = tab // tab 是 ArgoPanel 的第 2 个 useState
    const tree = mod.ArgoPanel(props)
    assert.ok(tree && tree.type === 'div', `${tab} 应渲染出面板根节点`)
  }

  // 引擎 tab 真实产出：七个分组卡 + 输入控件（防「渲染不抛错但内容是空」）
  reset()
  hooks.length = 0
  hooks[1] = 'engines'
  const flat = []
  // 迷你渲染器：createElement 替身不调用函数组件，这里补上——Card/Switch/
  // Field/PrimaryButton 都要真跑一遍，section/input 节点才存在，组件体里的
  // 未定义引用也才会在这里暴露。注意 React 语义：children 在 props.children
  // 上递给组件（单个 child 不是数组），替身只把 children 挂在节点上，这里补映射。
  const walk = (node) => {
    if (node === null || node === undefined) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') return
    if (typeof node.type === 'function') {
      const props = { ...node.props }
      if (node.children && node.children.length > 0) {
        props.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(props))
      return
    }
    flat.push(node)
    ;(node.children || []).forEach(walk)
  }
  walk(mod.ArgoPanel(props))
  const sections = flat.filter((node) => node.type === 'section')
  assert.ok(sections.length >= 7, `引擎 tab 应渲染 7 个分组卡，实际 ${sections.length}`)
  assert.ok(flat.some((node) => node.type === 'input'), '引擎 tab 应渲染输入控件')
  assert.ok(flat.some((node) => node.type === 'button'), '引擎 tab 应渲染保存按钮')

  // 只读态：表单不可写时渲染不崩（控件禁用由 props 下沉）
  reset()
  hooks.length = 0
  hooks[1] = 'engines'
  const roTree = mod.ArgoPanel({ ...props, useArgoForm: (select) => select({ status: 'ready', writable: false, value }) })
  assert.ok(roTree && roTree.type === 'div')
})

test('engines tab renders a control for every ENGINE_TOGGLES switch (no invisible group)', () => {
  // 上面的 mirror 测试只核对「specs.js 白名单 ↔ client.js 镜像」同名同字段，
  // 核对不到「这个 group 到底渲不渲染」。2026-10-21 实锤：`paid` 分组没进渲染
  // 清单，ARGO_PAID_SEARCH 与 ARGO_BUDGET_DEEPSEEK_SEARCH 在白名单、镜像、
  // 双语文案三处都齐全，面板上却完全不显示——用户配了预算却找不到入口，
  // 只会以为插件没装。
  //
  // 判据取「每个开关的标签都必须出现在渲染树里」，而不是「分组数量对得上」：
  // 后者在两组互相吞并、或多渲染一个空组时仍可能凑巧通过，前者直接锁住
  // 「用户能看见并可操作这一项」这件事本身。
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const props = {
    useArgoForm: (select) => select({
      status: 'ready',
      writable: true,
      value: { nativeTools: [], keyRefs: [], argoEnv: [] },
    }),
    set: async () => true,
    mutate: async () => true,
    credentials: {
      describe: async () => ({ ok: true, value: {} }),
      set: async () => ({ ok: true }),
      unset: async () => ({ ok: true }),
    },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    view: 'page',
  }
  reset()
  hooks.length = 0
  hooks[1] = 'engines'
  const texts = new Set()
  // 与「七个分组卡」那条测试同一套迷你渲染器（函数组件要真跑，children 要补映射）
  const walk = (node) => {
    if (node === null || node === undefined) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') {
      if (typeof node === 'string' || typeof node === 'number') texts.add(String(node))
      return
    }
    if (typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(nextProps))
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(mod.ArgoPanel(props))
  // 标签带 suffix（未配置时追加「（默认）」），故用前缀匹配而非全等。
  const visible = (label) => [...texts].some((text) => String(text).startsWith(label))
  const missing = [...mod.ENGINE_TOGGLES]
    .filter((spec) => !visible(spec.zh))
    .map((spec) => `${spec.name}(${spec.group})`)
  assert.deepEqual(
    missing, [],
    `这些开关定义了但面板上没有控件（分组未进渲染清单？）：${missing.join(', ')}`,
  )
})

test('dashboard tab renders metrics, workflow presets, and engine topology matrix', () => {
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const props = {
    useArgoForm: (select) => select({
      status: 'ready',
      writable: true,
      value: { nativeTools: ['argo_search'], keyRefs: ['DEEPSEEK_API_KEY'], argoEnv: [] },
    }),
    set: async () => true,
    mutate: async () => true,
    credentials: {
      describe: async () => ({ ok: true, value: { DEEPSEEK_API_KEY: { configured: true } } }),
      set: async () => ({ ok: true }),
      unset: async () => ({ ok: true }),
    },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    view: 'page',
  }
  reset()
  hooks.length = 0
  hooks[1] = 'dashboard'
  const flat = []
  const walk = (node) => {
    if (node === null || node === undefined) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') return
    flat.push(node)
    if (typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(nextProps))
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(mod.ArgoPanel(props))
  const sections = flat.filter((node) => node.type === 'section')
  assert.ok(sections.length >= 2, `dashboard tab 应渲染预设和矩阵卡，实际 ${sections.length}`)
  assert.ok(flat.some((node) => node.props && node.props.key === 'metrics'), 'dashboard 应包含 KPI 指标卡')
  assert.ok(flat.some((node) => node.props && node.props.key === 'presets'), 'dashboard 应包含工作流预设')
  assert.ok(flat.some((node) => node.props && node.props.key === 'matrix'), 'dashboard 应包含核心引擎拓扑矩阵')
})

test('SafeArgoPanel wraps ArgoPanel in an ErrorBoundary that isolates render failures', () => {
  const definition = loadBundle()
  class FakeComponent {
    constructor(props) { this.props = props; this.state = {} }
  }
  const react = {
    Component: FakeComponent,
    createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
    useState: () => [undefined, () => {}],
    useEffect: () => {},
    useRef: () => ({ current: new Set() }),
  }
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  assert.equal(typeof mod.PanelBoundary, 'function')
  const tree = mod.SafeArgoPanel({ view: 'page' })
  assert.equal(tree.type, mod.PanelBoundary)
  const inst = new mod.PanelBoundary({ children: 'ok' })
  inst.state = mod.PanelBoundary.getDerivedStateFromError(new Error('boom'))
  const fallback = inst.render()
  assert.equal(fallback.type, 'div')
  assert.match(String(fallback.children[0]), /boom/)
})

test('plugins.detail.section renders only for this bundle and label follows locale', () => {
  // 回归 issue #56：DSH 0.2.3 详情页头部用 view=summary、正文用 view=page 渲染同一
  // plugins.item 槽位。旧实现 PluginSummaryItem 强行覆写 view='summary'，导致正文
  // 配置区空白且摘要重复显示两次。必须通过实际注册进 slots 的组件入口验证，而不是绕过
  // 注册直接调 mod.ArgoPanel。
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })

  let activeLocale = 'zh'
  const registered = new Map()
  const value = {
    nativeTools: ['argo_search', 'argo_fetch'],
    keyRefs: ['DEEPSEEK_API_KEY'],
    argoEnv: [],
    searchProviderEnabled: true,
    fetchProviderEnabled: true,
  }
  const form = {
    getSnapshot: () => ({ status: 'ready', value, writable: true }),
    subscribe: () => () => {},
    set: async () => true,
    mutate: async () => true,
  }
  const ctx = {
    configForms: {
      get: () => form,
      whileServed: (_ns, register) => register(new Set(['wide-research'])),
    },
    slots: {
      inject: (_name, register) => register(),
      register: (options, component) => {
        registered.set(options.name, { options, component })
        return () => {}
      },
    },
    locale: { getSnapshot: () => ({ active: activeLocale }), subscribe: () => () => {} },
    remote: { credentials: {}, $on: () => () => {} },
    effect: (callback) => { callback() },
  }
  mod.apply(ctx)

  const detailEntry = registered.get('plugins.detail.section')
  const sectionEntry = registered.get('settings.section')
  assert.ok(detailEntry && sectionEntry)
  assert.equal(registered.has('plugins.item'), false, '第三方插件不应再注册进官方组 plugins.item')

  // label 跟随宿主语言切换
  assert.equal(detailEntry.options.label(), 'Argo 搜索')
  activeLocale = 'en'
  assert.equal(detailEntry.options.label(), 'Argo Search')
  assert.equal(sectionEntry.options.label(), 'Argo Search')
  activeLocale = 'zh'

  const baseProps = {
    useArgoForm: (select) => select(form.getSnapshot()),
    set: form.set,
    mutate: form.mutate,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: ctx.remote,
    locale: ctx.locale,
  }

  const renderEntry = (entry, extraProps) => {
    reset()
    hooks.length = 0
    let node = entry.component({ ...baseProps, ...extraProps })
    while (node && typeof node === 'object' && typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      node = node.type(nextProps)
    }
    return node
  }

  for (const subject of [
    { kind: 'bundle', pkg: { name: '@taxueseek/argo-dsh' } },
    { kind: 'row', pkg: { name: '@taxueseek/argo-dsh' }, row: { id: 'workbench' } },
  ]) {
    const out = renderEntry(detailEntry, { subject })
    assert.equal(typeof out, 'object', `本单位 ${subject.kind} 页应渲染完整配置面板`)
    assert.equal(out.type, 'div')
  }

  for (const subject of [
    { kind: 'bundle', pkg: { name: '@deepseek-ai/dsh-something-else' } },
    { kind: 'item', id: 'argo' },
    { kind: 'row', pkg: { name: 'other' }, row: { id: 'x' } },
  ]) {
    assert.equal(renderEntry(detailEntry, { subject }), null, `非本单位 ${subject.kind} 页不得渲染`)
  }
  assert.equal(renderEntry(detailEntry, {}), null, '没有 subject 时不得渲染')

  const sectionOut = renderEntry(sectionEntry, {})
  assert.equal(typeof sectionOut, 'object')
  assert.equal(sectionOut.type, 'div')
})

test('advanced tab exposes the pill and sidebar switches and writes them through set()', () => {
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })

  const writes = []
  let opened = 0
  const props = {
    useArgoForm: (select) => select({
      status: 'ready',
      writable: true,
      value: { nativeTools: ['argo_search'], keyRefs: [], argoEnv: [], selectionPill: true, sidebarEntry: false },
    }),
    set: async (field, next) => { writes.push([field, next]); return true },
    mutate: async () => true,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    openWorkbench: () => { opened += 1 },
  }

  reset()
  hooks.length = 0
  hooks[1] = 'advanced'
  const flat = []
  const walk = (node) => {
    if (node === null || node === undefined) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') return
    if (typeof node.type === 'function') {
      const childProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        childProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(childProps))
      return
    }
    flat.push(node)
    ;(node.children || []).forEach(walk)
  }
  walk(mod.ArgoPanel(props))

  const boxes = flat.filter((node) => node.type === 'input' && node.props && node.props.type === 'checkbox')
  const pill = boxes.find((node) => node.props['aria-label'] === '选中文字时显示「Argo 分析」浮层')
  const sidebar = boxes.find((node) => node.props['aria-label'] === '左侧栏显示「Argo 搜索」图标')
  assert.ok(pill, '高级页必须有划词浮层开关')
  assert.ok(sidebar, '高级页必须有侧栏图标开关')
  assert.equal(pill.props.checked, true)
  assert.equal(sidebar.props.checked, false)

  pill.props.onChange({ target: { checked: false } })
  sidebar.props.onChange({ target: { checked: true } })
  assert.deepEqual(writes, [['selectionPill', false], ['sidebarEntry', true]])

  const openBtn = flat.find((node) => node.type === 'button' && node.children?.includes('打开搜索工作台'))
  assert.ok(openBtn, '高级页必须提供打开搜索工作台按钮')
  openBtn.props.onClick()
  assert.equal(opened, 1)
})

test('engines tab saveEnvGroup persists edits and clears draft without ReferenceError', async () => {
  // 回归同类缺陷：saveEnvGroup 成功写入后引用了未定义的 specs 变量，导致保存必然抛
  // ReferenceError: specs is not defined，既在界面报红又清不掉 envDraft。
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })

  const writes = []
  const value = { nativeTools: [], keyRefs: [], argoEnv: [] }
  const props = {
    useArgoForm: (select) => select({ status: 'ready', writable: true, value }),
    set: async (field, next) => { writes.push({ field, next }); return true },
    mutate: async () => true,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    view: 'page',
  }

  const collect = (node, out = []) => {
    if (!node) return out
    if (Array.isArray(node)) { node.forEach((n) => collect(n, out)); return out }
    if (typeof node !== 'object') return out
    if (typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      return collect(node.type(nextProps), out)
    }
    out.push(node)
    ;(node.children || []).forEach((c) => collect(c, out))
    return out
  }

  // 首次渲染 engines tab 并编辑 ARGO_PROXY 输入框
  reset()
  hooks.length = 0
  hooks[1] = 'engines'
  let nodes = collect(mod.ArgoPanel(props))
  const proxyLabel = nodes.find((n) => n.type === 'label' && JSON.stringify(n.children).includes('argo 全局代理'))
  assert.ok(proxyLabel, '应找到 argo 全局代理 字段标签')
  const proxyInput = collect(proxyLabel).find((n) => n.type === 'input')
  assert.ok(proxyInput, '应找到 ARGO_PROXY 输入框')
  proxyInput.props.onChange({ target: { value: 'http://127.0.0.1:7890' } })

  // 第二次渲染拿到绑定了新 envDraft 的 net 分组保存按钮并点击
  reset()
  nodes = collect(mod.ArgoPanel(props))
  const saveButtons = nodes.filter((n) => n.type === 'button' && n.children.includes('保存'))
  assert.ok(saveButtons.length > 0, '应存在引擎分组保存按钮')
  for (const btn of saveButtons) btn.props.onClick()
  // 等微任务队列完成异步 saveEnvGroup
  await new Promise((resolve) => setTimeout(resolve, 10))

  assert.equal(writes.length, 1, '应写入一次 argoEnv')
  assert.equal(writes[0].field, 'argoEnv')
  assert.ok(writes[0].next.includes('ARGO_PROXY=http://127.0.0.1:7890'))

  // 第三次渲染检查状态提示为「已保存」且未报错，且 envDraft 已清空
  reset()
  nodes = collect(mod.ArgoPanel(props))
  const statusNode = nodes.find((n) => n.props && n.props.role === 'status')
  assert.ok(statusNode, '保存后应显示状态提示')
  assert.equal(statusNode.children[0], '已保存', `保存不应触发 ReferenceError，实际提示：${statusNode.children[0]}`)
})

test('Grok key saves bind only the saved endpoint; changing it requires a new credential save', async () => {
  const { react, hooks, reset } = statefulReact()
  const mod = loadBundle().factory(() => react)
  const stored = new Map()
  const value = { keyRefs: [], argoEnv: [] }
  const credentials = {
    set: async (ref, data) => { stored.set(ref, data); return { ok: true } },
    resolve: async ref => ({ value: stored.get(ref), source: 'file' }),
  }
  const props = {
    useArgoForm: select => select({ status: 'ready', writable: true, value }),
    set: async (name, next) => { value[name] = next; return true }, credentials,
  }
  function render(tab) {
    reset()
    hooks[1] = tab
    hooks[9] = true // showAllKeys
    const nodes = []
    const visit = node => {
      if (Array.isArray(node)) return node.forEach(visit)
      if (!node || typeof node !== 'object') return
      nodes.push(node)
      node.children.forEach(visit)
    }
    visit(mod.ArgoPanel(props))
    return key => nodes.find(n => n.props.key === key)
  }
  const saveBase = async base => {
    render('engines')('ARGO_GROK_BASE_URL').children[0].props.onChange({ target: { value: base } })
    render('engines')('grok').children[0].find(n => n.props.key === 'save').children[0][0].props.onClick()
    await new Promise(resolve => setImmediate(resolve))
  }
  const saveKey = async (ref, key, beforeSave) => {
    const body = () => render('keys')(ref).children[0].find(n => n.props.key === 'body').children[0]
    assert.equal(body()[0].props.type, 'password')
    body()[0].props.onChange({ target: { value: key } })
    if (beforeSave) await beforeSave()
    body()[1].children[0].find(n => n.props.key === 's').props.onClick()
    await new Promise(resolve => setImmediate(resolve))
  }
  const ref = 'ARGO_GROK_API_KEY'
  const base = 'https://api.example.test/v1'
  await saveKey(ref, 'test-custom')
  assert.equal(stored.size, 0, 'the default endpoint does not accept a dedicated key')
  for (const invalid of ['http://example.test', 'https://name@example.test', base + '?token=fake', base + '#fragment']) {
    await saveBase(invalid)
    assert.deepEqual(value.argoEnv, [])
  }
  await saveBase(base + '/')
  await saveKey(ref, 'test-custom')
  assert.ok(value.keyRefs.includes(ref))
  const env = await resolveArgoEnv(value, { credentials })
  assert.equal(env[ref], 'test-custom')
  assert.equal(env.ARGO_GROK_KEY_BASE_URL, base)
  const previous = stored.get(ref)
  await saveKey(ref, 'test-stale', () => saveBase(base + '/other'))
  assert.equal(stored.get(ref), previous, 'do not bind a pending key to a newly changed URL')
  assert.equal((await resolveArgoEnv(value, { credentials }))[ref], undefined)
  await saveKey(ref, 'test-rotated')
  const rotated = await resolveArgoEnv(value, { credentials })
  assert.equal(rotated[ref], 'test-rotated')
  assert.equal(rotated.ARGO_GROK_KEY_BASE_URL, base + '/other')
  assert.doesNotMatch(JSON.stringify(value), /test-custom|test-rotated|ARGO_GROK_KEY_BASE_URL/)
})

test('keys tab does not leak raw keySource i18n key for unknown hyphenated source', () => {
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const props = {
    useArgoForm: (select) => select({ status: 'ready', writable: true, value: { nativeTools: [], keyRefs: [], argoEnv: [] } }),
    set: async () => true,
    mutate: async () => true,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    view: 'page',
  }

  // 预置 tab='keys' 与 credentials（hooks[6]）
  reset()
  hooks.length = 0
  hooks[1] = 'keys'
  hooks[6] = {
    DEEPSEEK_API_KEY: { configured: true, writable: true, source: 'custom-vault' },
    TAVILY_API_KEY: { configured: true, writable: true, source: 'project-env' },
  }
  const texts = []
  const walk = (node) => {
    if (!node) return
    if (Array.isArray(node)) { node.forEach(walk); return }
    if (typeof node !== 'object') { texts.push(String(node)); return }
    if (typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      walk(node.type(nextProps))
      return
    }
    ;(node.children || []).forEach(walk)
  }
  walk(mod.ArgoPanel(props))
  assert.ok(texts.some((s) => s.includes('项目 .env')), '已知 source=project-env 应正常显示中文标签')
  assert.ok(!texts.some((s) => s.includes('keySourceCustomVault')), '未知连字符 source 不应泄漏原始 i18n key')
})

test('ArgoPanel in English locale leaks zero CJK characters across all 7 tabs and summary', () => {
  // 多语言机械门禁：切到 en 后，7 个页签（含 routeHealth 有样本态）与 summary 视图
  // 不得残留硬编码中文，避免双语字典维护漏项。
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const value = {
    nativeTools: ['argo_search', 'argo_fetch'],
    keyRefs: ['DEEPSEEK_API_KEY'],
    argoEnv: ['ARGO_NO_CACHE=1'],
    searchProviderEnabled: true,
    fetchProviderEnabled: true,
  }
  const props = {
    useArgoForm: (select) => select({ status: 'ready', writable: true, value }),
    set: async () => true,
    mutate: async () => true,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: { $on: () => () => {} },
    locale: { getSnapshot: () => ({ active: 'en' }), subscribe: () => () => {} },
    view: 'page',
  }
  const collectTexts = (node, out = []) => {
    if (!node) return out
    if (Array.isArray(node)) { node.forEach((n) => collectTexts(n, out)); return out }
    if (typeof node !== 'object') { out.push(String(node)); return out }
    if (typeof node.type === 'function') {
      const nextProps = { ...node.props }
      if (node.children && node.children.length > 0) {
        nextProps.children = node.children.length === 1 ? node.children[0] : node.children
      }
      return collectTexts(node.type(nextProps), out)
    }
    if (typeof node.props?.placeholder === 'string') out.push(node.props.placeholder)
    ;(node.children || []).forEach((c) => collectTexts(c, out))
    return out
  }
  const leaks = []
  for (const tab of ['dashboard', 'access', 'tools', 'engines', 'keys', 'research', 'advanced']) {
    reset()
    hooks.length = 0
    hooks[1] = tab
    if (tab === 'dashboard') {
      // hooks[14] = routeHealth
      hooks[14] = {
        summary: { total: 10, fallbackRate: 0.2, langCounts: { en: 8 }, topDomains: [{ name: 'tech', count: 5 }] },
        samples: [{ domain: 'tech', engine: 'brave', effective_lang: 'en', intents: ['docs'], confidence: 0.9 }],
      }
    }
    const cjk = [...new Set(collectTexts(mod.ArgoPanel(props)).filter((s) => /[\u4e00-\u9fff]/.test(s)))]
    if (cjk.length > 0) leaks.push(`${tab}: ${cjk.join(' | ')}`)
  }
  assert.deepEqual(leaks, [], `英文模式下仍残留硬编码中文：\n${leaks.join('\n')}`)
})

test('workbench-client sidebar.panellist label uses locale-aware thunk (no hardcoded CJK)', () => {
  const src = readFileSync(new URL('../dsh/workbench-client.js', import.meta.url), 'utf8')
  assert.doesNotMatch(src, /id:\s*'argo-workbench'[^}]*label:\s*'Argo 搜索'/,
    'sidebar.panellist 的 label 应使用随 locale 切换的函数，而非硬编码中文字符串')
  assert.match(src, /id:\s*'argo-workbench'[^}]*label:\s*\(\)\s*=>/,
    'sidebar.panellist 应提供 label thunk 供 DSH resolveSlotLabel 响应语言切换')
})

test('ArgoPanel never touches uninjected props.remote.pluginManager (Cordis Proxy guard)', () => {
  const definition = loadBundle()
  const { react, hooks, reset } = statefulReact()
  const effects = []
  react.useEffect = (fn) => { effects.push(fn) }
  const mod = definition.factory((id) => {
    if (id === 'react') return react
    throw new Error(`unexpected require: ${id}`)
  })
  const strictRemote = new Proxy({ $on: () => () => {} }, {
    get(target, prop) {
      if (prop === 'pluginManager') {
        throw new Error('cannot get property "remote.pluginManager" without inject')
      }
      return target[prop]
    },
  })
  const props = {
    useArgoForm: (select) => select({ status: 'ready', writable: true, value: { nativeTools: [], keyRefs: [], argoEnv: [] } }),
    set: async () => true,
    mutate: async () => true,
    credentials: { describe: async () => ({ ok: true, value: {} }) },
    remote: strictRemote,
    locale: { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} },
    checkUpdate: async () => ({ ok: true, value: { status: 'listed', versions: [] } }),
  }
  reset()
  hooks.length = 0
  const tree = mod.ArgoPanel(props)
  assert.ok(tree && tree.type === 'div')
  for (const eff of effects) {
    const cleanup = eff()
    if (typeof cleanup === 'function') cleanup()
  }
})

test('instant DSH startup: immediately=true, slots-only top-level inject, synchronous sidebar registration without RPC/network', () => {
  const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  assert.equal(pkg.dsh?.client?.immediately, true, 'package.json dsh.client.immediately must be true so DSH loads argo immediately')
  assert.ok(!Array.isArray(pkg.dsh?.client?.inject) || pkg.dsh.client.inject.length === 0,
    'package.json dsh.client.inject must not block startup on heavy UI bundles')

  let definition
  const sandbox = {
    window: { __ModuleLoader__: { load: (v) => { definition = v } } },
    document: { addEventListener: () => {}, removeEventListener: () => {} },
    navigator: { language: 'zh-CN' },
    URL,
    console,
  }
  sandbox.globalThis = sandbox
  vm.runInNewContext(readFileSync(new URL('../dsh/client.js', import.meta.url), 'utf8'), sandbox)
  const mod = factory(definition)
  assert.equal(JSON.stringify(mod.inject), JSON.stringify(['slots']))

  const registered = []
  const deferredInjects = []
  const ctx = {
    slots: {
      inject: (_name, reg) => reg(),
      register: (options, component) => { registered.push({ options, component }); return () => {} },
    },
    inject: (deps, cb) => { deferredInjects.push({ deps, cb }) },
    effect: (cb) => { cb() },
  }
  // Apply with ONLY slots — NO configForms, NO remote, NO remote.credentials!
  mod.apply(ctx)
  const names = registered.map((r) => r.options.name).sort()
  assert.deepEqual(names, ['argo.session', 'main', 'shell.overlay', 'sidebar.panellist'])
  assert.ok(deferredInjects.some((d) => d.deps.includes('configForms') && d.deps.includes('remote.credentials')),
    'settings panel must defer RPC services into a child ctx.inject scope')
})

test('DSH 0.4.0-alpha.1 Cordis associated service keys use colon separator when host registers colon keys', () => {
  const definition = loadBundle()
  const mod = factory(definition)

  const runWithProps = (props) => {
    const deferredInjects = []
    const ctx = {
      reflect: { props },
      slots: {
        inject: (_name, reg) => reg(),
        register: () => () => {},
      },
      inject: (deps, cb) => { deferredInjects.push({ deps, cb }) },
      effect: (cb) => { cb() },
    }
    mod.apply(ctx)
    return deferredInjects
  }

  // DSH 0.4.0-alpha.1: host registers colon-separated associated services
  const v04 = runWithProps({ 'remote:credentials': {}, 'remote:pluginManager': {} })
  assert.ok(v04.some((d) => d.deps.includes('remote:pluginManager') && d.deps.includes('remoteAccess')),
    '0.4.0-alpha.1 must inject remote:pluginManager without relying on P19 compat shim')
  assert.ok(v04.some((d) => d.deps.includes('configForms') && d.deps.includes('remote:credentials')),
    '0.4.0-alpha.1 must inject remote:credentials without relying on P19 compat shim')

  // DSH 0.4.0-alpha.1 before remote:credentials registers (only another colon key exists)
  const v04Early = runWithProps({ 'uiSession:sessionStatus': {} })
  assert.ok(v04Early.some((d) => d.deps.includes('remote:credentials')),
    'colon key convention on uiSession:* should select remote:credentials')

  // DSH 0.3.x: host registers dotted associated services
  const v03 = runWithProps({ 'remote.credentials': {}, 'remote.pluginManager': {} })
  assert.ok(v03.some((d) => d.deps.includes('remote.pluginManager') && d.deps.includes('remoteAccess')),
    '0.3.x must keep dotted remote.pluginManager')
  assert.ok(v03.some((d) => d.deps.includes('configForms') && d.deps.includes('remote.credentials')),
    '0.3.x must keep dotted remote.credentials')
})
