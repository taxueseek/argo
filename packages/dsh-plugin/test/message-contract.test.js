import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { normalizeLlmMessages, validateMessage } from '../dsh/message-contract.js'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '../../..')

test('message contract preserves assistant role and attaches ModelMessageSource', () => {
  const out = normalizeLlmMessages([
    { role: 'assistant', content: [{ type: 'text', text: 'answer' }] },
    { role: 'user', content: [{ type: 'text', text: 'question' }] },
  ], { provider: 'deepseek', model: 'test-model' })
  assert.equal(out[0].role, 'assistant')
  assert.deepEqual(out[0].source, { kind: 'model', provider: 'deepseek', model: 'test-model' })
  assert.deepEqual(out[1].source, { kind: 'user' })
  assert.doesNotThrow(() => out.forEach(validateMessage))
})

test('message contract rejects assistant history without source', () => {
  assert.throws(
    () => validateMessage({ role: 'assistant', content: [] }),
    /assistant.*source|source.*assistant/i,
  )
})

test('host slot contract is the single source used by registration tests', () => {
  const slots = JSON.parse(readFileSync(join(root, 'contracts/host-slots.json'), 'utf8'))
  assert.equal(slots.version, 1)
  const names = Object.fromEntries(slots.slots.map((slot) => [slot.name, slot]))
  assert.equal(names['shell.overlay'].kind, 'list')
  assert.equal(names['shell.overlay'].option, 'id')
  assert.equal(names['plugins.detail.section'].kind, 'list')
  assert.equal(names['settings.section'].kind, 'list')
})
