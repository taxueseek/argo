// slots.test.js — dsh-plugin 客户端槽位口径门禁（防「自造槽位」与「option 名字给错」复发）。
//
// ## 为什么要这道门
//
// 客户端插件只有往宿主**已声明**的槽位里注册才会被渲染。槽位名写错，或凭印象
// 编一个官方目录里没有的 key，宿主不会报错：`ctx.slots.inject(name, cb)` 是
// 声明感知的订阅，等不到声明就永远不执行回调，功能静默消失——没有异常、没有
// 控制台提示，只有「按钮就是不出现」。
//
// 划词浮层（选中对话文字后弹出的「Argo 分析」）就是这样消失的：它注册进一个
// 从来没有任何包声明过的 `global`，而其余四个槽位都正常，所以侧栏图标、设置页
// 一切如常，唯一失效的是这条订阅的回调。
//
// ## 规则
//
// 1. `dsh/` 下任何 `.slots.inject('<name>'` 与 `.slots.register({ name: '<name>'`
//    的 name 必须登记在 SLOTS_IN_USE 里；
// 2. SLOTS_IN_USE 只收本插件真用到的官方槽位，登记时要写属主包；新增一条前
//    先用 check-mounts.mjs 核对官方目录（`--explain <key>`），不要照报错文案猜；
// 3. option 名由槽位 kind 决定：`list` 必须给 `id`，`keyed` 必须给 `key`。
//    给错宿主直接抛（`list slot "<key>" requires options.id`），条目挂不上。

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const PKG_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const DSH_DIR = join(PKG_ROOT, 'dsh')

// 槽位名 → { kind, owner }。kind 决定注册时给 id 还是 key；owner 是声明该槽位
// 的官方包，改动前先用 check-mounts.mjs --explain 复核。
const SLOTS_IN_USE = new Map([
  ['main', { kind: 'keyed', owner: '@deepseek-ai/dsh-client-ui-layout' }],
  ['sidebar.panellist', { kind: 'list', owner: '@deepseek-ai/dsh-client-ui-sidebar' }],
  ['shell.overlay', { kind: 'list', owner: '@deepseek-ai/dsh-client-ui-layout' }],
  ['settings.section', { kind: 'list', owner: '@deepseek-ai/dsh-client-ui-settings' }],
  ['plugins.detail.section', { kind: 'list', owner: '@deepseek-ai/dsh-client-ui-plugin-manager' }],
])

const OPTION_BY_KIND = { list: 'id', keyed: 'key' }

function clientFiles() {
  return readdirSync(DSH_DIR)
    .filter((name) => name.endsWith('.js') || name.endsWith('.mjs'))
    .sort()
    .map((name) => join(DSH_DIR, name))
}

/** 从客户端源码里抠出每一处槽位调用：做了什么（inject/register）、槽位名、行号。 */
function slotCalls(file) {
  const text = readFileSync(file, 'utf8')
  const calls = []
  const lineOf = (index) => text.slice(0, index).split('\n').length
  const rel = relative(PKG_ROOT, file)

  for (const m of text.matchAll(/\.slots\.inject\(\s*'([^']+)'/g)) {
    calls.push({ where: `${rel}:${lineOf(m.index)}`, form: 'inject', name: m[1], options: '' })
  }
  for (const m of text.matchAll(/\.slots\.register\(\s*\{([^{}]*)\}/g)) {
    const named = /name:\s*'([^']+)'/.exec(m[1])
    if (named === null) continue
    calls.push({ where: `${rel}:${lineOf(m.index)}`, form: 'register', name: named[1], options: m[1] })
  }
  return calls
}

function allCalls() {
  return clientFiles().flatMap(slotCalls)
}

test('槽位名必须在 SLOTS_IN_USE 里：自造槽位不报错，只会静默不渲染', () => {
  const offenders = allCalls()
    .filter((call) => !SLOTS_IN_USE.has(call.name))
    .map((call) => `${call.where}  ${call.form}(${JSON.stringify(call.name)})`)

  assert.deepEqual(
    offenders,
    [],
    '官方目录里没有这些槽位。先跑 check-mounts.mjs --explain <key> 核对，确属官方槽位再登记进 SLOTS_IN_USE；'
      + `否则 inject 等不到声明、回调永不执行：\n  ${offenders.join('\n  ')}`,
  )
})

test('注册 option 与槽位 kind 对齐：list 给 id、keyed 给 key', () => {
  const offenders = []
  for (const call of allCalls()) {
    if (call.form !== 'register') continue
    const slot = SLOTS_IN_USE.get(call.name)
    if (slot === undefined) continue // 未登记槽位由上一条用例报
    const wanted = OPTION_BY_KIND[slot.kind]
    if (!new RegExp(`\\b${wanted}:`).test(call.options)) {
      offenders.push(`${call.where}  ${call.name}（${slot.kind} 需 options.${wanted}）`)
    }
  }
  assert.deepEqual(offenders, [], `宿主对 option 名是硬契约，给错直接抛：\n  ${offenders.join('\n  ')}`)
})

test('划词浮层挂在 shell.overlay 且带 id', () => {
  const pill = allCalls().filter((call) => call.form === 'register' && call.name === 'shell.overlay')
  assert.equal(pill.length, 1, '划词浮层必须有且只有一条 shell.overlay 注册')
  assert.match(
    pill[0].options,
    /id:\s*'argo-workbench-pill'/,
    'shell.overlay 是 list 槽位，条目 id 固定为 argo-workbench-pill',
  )
})

test('界面开关由配置驱动：侧栏图标在 sidebarEntry 为真时才注册，浮层读 selectionPill', () => {
  // 两个开关住在宿主配置里（index.js 的 Config / runner.js 的 DEFAULTS），客户端只读
  // 快照。侧栏图标一旦被无条件注册，配置里的开关就形同虚设——这条用例盯的就是那种
  // 退步：注册必须落在读开关的 syncSidebar 里，并订阅配置变化。
  const file = join(DSH_DIR, 'workbench-client.js')
  const text = readFileSync(file, 'utf8')
  const at = (needle) => {
    const index = text.indexOf(needle)
    assert.ok(index >= 0, `workbench-client.js 里找不到：${needle}`)
    return index
  }

  const sidebarSwitch = at("readSwitch(ctx, 'sidebarEntry', true)")
  const sidebarRegister = at("name: 'sidebar.panellist'")
  assert.ok(
    sidebarSwitch < sidebarRegister,
    'sidebar.panellist 的注册必须在读 sidebarEntry 的 syncSidebar 之内，不能无条件注册',
  )
  assert.ok(
    at('form.subscribe(syncSidebar)') > sidebarRegister,
    '必须在配置变化时重新判定侧栏图标，否则开关要重启才生效',
  )
  assert.ok(
    at("readSwitch(ctx, 'selectionPill', true)") < at('window.getSelection'),
    '划词浮层要先读 selectionPill 再决定是否显示',
  )
})

