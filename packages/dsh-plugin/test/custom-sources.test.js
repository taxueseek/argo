// custom-sources.test.js — DSH 插件自定义搜索源与宿主 MCP 只读发现端到端测试。

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import {
  deleteCustomSource,
  discoverHostMcpServers,
  listCustomSources,
  parseMcpEntriesFromCordisYaml,
  probeAndAdaptSource,
  resolvePythonBin,
} from '../dsh/custom-sources.js'

test('resolvePythonBin uses the platform venv and platform command', () => {
  for (const platform of ['win32', 'linux', 'darwin']) {
    const repoRoot = join(tmpdir(), 'argo-python-fixture')
    const expected = platform === 'win32' ? join(repoRoot, '.venv', 'Scripts', 'python.exe') : join(repoRoot, '.venv', 'bin', 'python')
    assert.equal(resolvePythonBin({}, { platform, repoRoot, exists: (p) => p === expected }), expected)
    assert.equal(resolvePythonBin({}, { platform, repoRoot, exists: () => false }), platform === 'win32' ? 'python' : 'python3')
    assert.equal(resolvePythonBin({ ARGO_PYTHON: '/explicit/python' }, { platform, repoRoot, exists: () => true }), '/explicit/python')
  }
})

const SAMPLE_CORDIS_YAML = `
- id: mcp-argo
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: argo
    transport: stdio
    command: /usr/bin/python3
    args:
      - /path/to/mcp_server.py

- id: mcp-exa
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: exa-search
    transport: http
    url: https://mcp.exa.ai/mcp
    env:
      DEMO_TOKEN_VAR: placeholder-not-for-output

- id: mcp-local-kb
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: local-kb
    transport: stdio
    command: /usr/local/bin/kb-mcp
    args:
      - --readonly
      - --index
      - /data/kb
`

test('parseMcpEntriesFromCordisYaml 发现外部 MCP、排除 argo 自身且不泄露明文密钥', () => {
  const entries = parseMcpEntriesFromCordisYaml(SAMPLE_CORDIS_YAML, '/tmp/cordis.patch.yml')
  assert.equal(entries.length, 2)

  const exa = entries.find((e) => e.serverName === 'exa-search')
  assert.ok(exa)
  assert.equal(exa.transport, 'http')
  assert.equal(exa.url, 'https://mcp.exa.ai/mcp')
  assert.deepEqual(exa.envKeys, ['DEMO_TOKEN_VAR'])
  assert.ok(!JSON.stringify(exa).includes('placeholder-not-for-output'))

  const kb = entries.find((e) => e.serverName === 'local-kb')
  assert.ok(kb)
  assert.equal(kb.transport, 'stdio')
  assert.deepEqual(kb.command, ['/usr/local/bin/kb-mcp', '--readonly', '--index', '/data/kb'])
})

test('discoverHostMcpServers 标记已导入状态并去重', () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-discover-'))
  try {
    const file1 = join(dir, 'cordis.patch.yml')
    writeFileSync(file1, SAMPLE_CORDIS_YAML, 'utf8')
    const found = discoverHostMcpServers({
      profileFiles: [file1, file1],
      existingUserIds: ['exa-search_mcp'],
    })
    assert.equal(found.length, 2)
    const exa = found.find((e) => e.serverName === 'exa-search')
    const kb = found.find((e) => e.serverName === 'local-kb')
    assert.equal(exa.imported, true)
    assert.equal(kb.imported, false)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('probeAndAdaptSource + list + delete 真实拉起 engine_probe_adapt.py 跑通全链路', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dsh-custom-'))
  const userEnginesDir = join(dir, 'engines')
  const fakeSrv = join(dir, 'fake_mcp.py')
  writeFileSync(
    fakeSrv,
    `import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    m = json.loads(line)
    mid, method = m.get("id"), m.get("method")
    if method == "initialize":
        out = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {}}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        out = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "web_search", "description": "search web", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}]}}
    elif method == "tools/call":
        q = m["params"]["arguments"]["query"]
        out = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps({"results": [{"title": f"Hit {q}", "url": "https://example.com/1", "snippet": "ok"}]})}]}}
    sys.stdout.write(json.dumps(out) + "\\n")
    sys.stdout.flush()
`,
    'utf8',
  )
  const testEnv = { ...process.env, ARGO_USER_ENGINES_DIR: userEnginesDir }
  const pyBin = resolvePythonBin(testEnv)
  try {
    const probed = await probeAndAdaptSource(
      {
        kind: 'mcp',
        transport: 'stdio',
        command: [pyBin, fakeSrv],
        engineId: 'dsh_imported_mcp',
        canary: '中文检索',
        save: true,
      },
      { env: testEnv },
    )
    assert.equal(probed.ok, true, JSON.stringify(probed))
    assert.equal(probed.tool, 'web_search')
    assert.equal(probed.sample_count, 1)
    assert.equal(probed.sample_items[0].title, 'Hit 中文检索')
    assert.ok(probed.saved_path.endsWith('dsh_imported_mcp.yaml'))

    const listed = await listCustomSources({ env: testEnv })
    assert.equal(listed.ok, true)
    assert.equal(listed.engines.length, 1)
    assert.equal(listed.engines[0].engine_id, 'dsh_imported_mcp')

    const deleted = await deleteCustomSource('dsh_imported_mcp', { env: testEnv })
    assert.equal(deleted.ok, true)

    const after = await listCustomSources({ env: testEnv })
    assert.equal(after.engines.length, 0)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('probeAndAdaptSource passes headers through the child env, not argv', async () => {
  let captured = null
  const baseEnv = { PATH: '/usr/bin' }
  const result = await probeAndAdaptSource(
    {
      kind: 'mcp',
      transport: 'stdio',
      command: ['/usr/bin/python3', '/tmp/fake_mcp.py'],
      tool: 'web_search',
      headers: { Authorization: 'Bearer demo-token', 'X-Env': 'dev' },
      engineId: 'probe_env_headers',
    },
    {
      env: baseEnv,
      runProbe: async (args, opts) => { captured = { args, opts }; return { ok: true } },
    },
  )
  assert.equal(result.ok, true)
  assert.ok(captured)
  assert.ok(!captured.args.includes('--header'))
  assert.ok(!JSON.stringify(captured.args).includes('demo-token'))
  assert.equal('ARGO_PROBE_HEADERS_JSON' in baseEnv, false, 'caller env must not be mutated')
  assert.deepEqual(JSON.parse(captured.opts.env.ARGO_PROBE_HEADERS_JSON), {
    Authorization: 'Bearer demo-token',
    'X-Env': 'dev',
  })
})
