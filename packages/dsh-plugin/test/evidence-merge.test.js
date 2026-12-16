// evidence-merge.test.js — 证据评分按 URL 对齐，不能按已排序数组下标错配。
import test from 'node:test'
import assert from 'node:assert/strict'
import { mergeEvidenceScores } from '../dsh/workbench-search.js'

test('mergeEvidenceScores maps credibility by URL even when evidence output is reordered', () => {
  const cards = [
    { url: 'https://b.example/a', credibility: 0.4 },
    { url: 'https://a.example/b', credibility: 0.4 },
  ]
  const scored = [
    { url: 'https://a.example/b', credibility: { final: 0.91, authority: { tier: 'high', reason: 'official' } } },
    { url: 'https://b.example/a', credibility: { final: 0.22, authority: { tier: 'low', reason: 'blog' } } },
  ]
  const out = mergeEvidenceScores(cards, scored)
  assert.equal(out[0].credibility, 0.22)
  assert.equal(out[0].authorityTier, 'low')
  assert.equal(out[1].credibility, 0.91)
  assert.equal(out[1].authorityTier, 'high')
})

test('mergeEvidenceScores leaves cards without matching scored URL unchanged', () => {
  const cards = [{ url: 'https://missing.example', credibility: 0.5, extra: 'keep' }]
  const out = mergeEvidenceScores(cards, [{ url: 'https://other.example', credibility: { final: 0.9 } }])
  assert.deepEqual(out[0], { url: 'https://missing.example', credibility: 0.5, extra: 'keep' })
})

test('normalizeCandidates carries fetched evidence summary as verified text', async () => {
  const { normalizeCandidates } = await import('../dsh/workbench-search.js')
  const cards = normalizeCandidates({ results: [{
    title: 'Official doc', url: 'https://docs.python.org/3/', source: 'docs',
    snippet: 'short', summary: 'fetched body summary', has_fetched_evidence: true,
    post_fetch_absorption: 0.8, credibility_fast: 0.82,
  }] })
  assert.equal(cards.length, 1)
  assert.equal(cards[0].verifiedText, 'fetched body summary')
  assert.equal(cards[0].verified, true)
  assert.equal(cards[0].credibility, 0.82)
})
