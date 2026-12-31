export async function boundedMap(items, concurrency, mapper) {
  const results = new Array(items.length); let cursor = 0
  const worker = async () => {
    while (true) { const index = cursor; cursor += 1; if (index >= items.length) return; results[index] = await mapper(items[index], index) }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, worker))
  return results
}
export async function quorumBoundedMap(items, concurrency, mapper, options = {}) {
  const total = items.length; if (total === 0) return []; const parentSignal = options.signal; const graceMs = Number.isFinite(options.graceMs) ? Math.max(0, options.graceMs) : 15_000
  const quorumRatio = Number.isFinite(options.quorumRatio)
    ? Math.min(1, Math.max(0.5, options.quorumRatio))
    : 0.75
  // quorum 已不可达时给悬决轨道的绝对上限。失败轨不计入 quorum 之后，grace 定时器只在
  // 成功数达标后才装：多数轨失败 + 少数轨悬决时它永远不会触发，只能等宿主超时
  // （2026-12-25 实测 6 轨 5 败 1 悬决，600ms 仍不返回）。该值远大于 graceMs，
  // 健康慢轨仍拿得到完整预算。
  const maxPendingMs = Number.isFinite(options.maxPendingMs) ? Math.max(0, options.maxPendingMs) : 180_000
  const quorumTarget = total >= 2 && graceMs > 0 ? Math.ceil(total * quorumRatio) : total; const results = new Array(total); const controllers = items.map(() => new AbortController())
  const settled = new Array(total).fill(false); let settledCount = 0; let completedCount = 0; let graceTimer = null; let stragglerCutoffFired = false
  let pendingTimer = null; let noQuorumCutoffFired = false
  let cursor = 0
  const onParentAbort = () => {
    for (const ctrl of controllers) { if (!ctrl.signal.aborted) ctrl.abort(parentSignal?.reason ?? 'parent_aborted') }
  }
  if (parentSignal) {
    if (parentSignal.aborted) onParentAbort()
    else parentSignal.addEventListener('abort', onParentAbort, { once: true })
  }
  const maybeArmGraceTimer = () => {
    if (graceTimer || stragglerCutoffFired || graceMs <= 0) return; if (completedCount < quorumTarget || completedCount >= total) return
    graceTimer = setTimeout(() => {
      stragglerCutoffFired = true
      for (let i = 0; i < total; i += 1) {
        if (!settled[i] && !controllers[i].signal.aborted) {controllers[i].abort('straggler_cutoff')}
      }
    }, graceMs)
    if (typeof graceTimer.unref === 'function') graceTimer.unref()
  }
  const maybeArmNoQuorumTimer = () => {
    if (pendingTimer || noQuorumCutoffFired || maxPendingMs <= 0 || graceMs <= 0) return
    const pending = total - settledCount
    // 剩余轨道全部成功也够不到 quorum，且仍有悬决：grace 定时器永远装不上，另起一道绝对上限
    if (pending === 0 || completedCount + pending >= quorumTarget) return
    pendingTimer = setTimeout(() => {
      noQuorumCutoffFired = true
      for (let i = 0; i < total; i += 1) {
        if (!settled[i] && !controllers[i].signal.aborted) {controllers[i].abort('no_quorum_cutoff')}
      }
    }, maxPendingMs)
    if (typeof pendingTimer.unref === 'function') pendingTimer.unref()
  }
  const runOne = async (index) => {
    const item = items[index]; const ctrl = controllers[index]; let onStragglerAbort
    const stragglerPromise = new Promise((resolve) => {
      onStragglerAbort = () => {
        const reason = ctrl.signal.reason
        if (reason === 'straggler_cutoff') {
          resolve({
            track: item,
            status: 'cancelled_straggler',
            error: `cancelled_straggler: exceeded quorum grace window (${graceMs}ms)`,
          })
        } else if (reason === 'no_quorum_cutoff') {
          resolve({
            track: item,
            status: 'cancelled_no_quorum',
            error: `cancelled_no_quorum: quorum unreachable (${completedCount}/${quorumTarget} succeeded), pending tracks cut after ${maxPendingMs}ms`,
          })
        }
      }
      ctrl.signal.addEventListener('abort', onStragglerAbort, { once: true })
    })
    const mapperPromise = Promise.resolve().then(() => mapper(item, index, ctrl.signal))
    let trackSucceeded = false
    try {
      const outcome = await Promise.race([mapperPromise, stragglerPromise,]); results[index] = outcome
      trackSucceeded = Boolean(outcome && outcome.status !== 'failed' && outcome.status !== 'cancelled_straggler' && outcome.status !== 'cancelled_no_quorum' && !outcome.error)
    } catch (err) {
      const reason = ctrl.signal.aborted ? ctrl.signal.reason : undefined
      const isStraggler = reason === 'straggler_cutoff'; const isNoQuorum = reason === 'no_quorum_cutoff'
      results[index] = {
        track: item,
        status: isStraggler ? 'cancelled_straggler' : isNoQuorum ? 'cancelled_no_quorum' : 'failed',
        error: isStraggler
          ? `cancelled_straggler: exceeded quorum grace window (${graceMs}ms)`
          : isNoQuorum
            ? `cancelled_no_quorum: quorum unreachable (${completedCount}/${quorumTarget} succeeded), pending tracks cut after ${maxPendingMs}ms`
            : String(err),
      }
    } finally {
      mapperPromise.catch(() => {})
      ctrl.signal.removeEventListener('abort', onStragglerAbort); settled[index] = true; settledCount += 1
      if (trackSucceeded) { completedCount += 1; maybeArmGraceTimer() }
      maybeArmNoQuorumTimer()
    }
  }
  const worker = async () => {
    while (true) {
      const index = cursor; cursor += 1; if (index >= total) return
      if (stragglerCutoffFired || noQuorumCutoffFired) {
        const isStraggler = stragglerCutoffFired
        results[index] = {
          track: items[index],
          status: isStraggler ? 'cancelled_straggler' : 'cancelled_no_quorum',
          error: isStraggler
            ? `cancelled_straggler: skipped after quorum cutoff (${graceMs}ms)`
            : `cancelled_no_quorum: skipped after quorum-unreachable cutoff (${maxPendingMs}ms)`,
        }
        settled[index] = true; settledCount += 1
        continue
      }
      await runOne(index)
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(Math.max(1, concurrency), total) }, worker))
  } finally { if (graceTimer) clearTimeout(graceTimer); if (pendingTimer) clearTimeout(pendingTimer); if (parentSignal) parentSignal.removeEventListener('abort', onParentAbort) }
  return results
}
export function buildFollowUpPlan(outcomes, maxTracks = 2, cliffordAnalysis = null, mainQuestion = '') {
  const limit = Math.max(0, Math.floor(maxTracks)); if (limit === 0 || !Array.isArray(outcomes) || outcomes.length === 0) return []; const followUps = []; const seenTracks = new Set()
  for (const outcome of outcomes) {
    if (followUps.length >= limit) break; if (!outcome?.error || !outcome.track) continue; const trackKey = String(outcome.track.id || ''); if (trackKey && seenTracks.has(trackKey)) continue
    if (trackKey) seenTracks.add(trackKey)
    followUps.push({
      id: `${outcome.track.id}-followup`,
      title: `补漏：${outcome.track.title}`,
      question: outcome.track.question,
      rationale: `Targeted retry after track failure (${String(outcome.error).slice(0, 120)}).`,
      depends_on: [],
    })
  }
  if (cliffordAnalysis?.enabled && followUps.length < limit) {
    const qBase = String(mainQuestion || '').trim().slice(0, 80)
    for (let i = 0; i < (cliffordAnalysis.wedgeTensions || []).length && followUps.length < limit; i += 1) {
      const t = cliffordAnalysis.wedgeTensions[i]
      const fid = `wedge-reconcile-${i + 1}`
      if (seenTracks.has(fid)) continue
      seenTracks.add(fid)
      const entity = String(t.entity || '').trim()
      followUps.push({
        id: fid,
        title: `外积张力核验：${entity || t.trackA}`,
        question: `${qBase} ${entity} 官方 一手 核实 口径`.trim().slice(0, 200),
        rationale: `Clifford wedge reconciliation (${t.kind}): ${String(t.detail || '').slice(0, 160)}`,
        depends_on: [],
      })
    }
    const profiles = Object.entries(cliffordAnalysis.trackProfiles || {})
      .sort((a, b) => (a[1].globalWedgeNorm ?? 0) - (b[1].globalWedgeNorm ?? 0))
    for (const [tid, prof] of profiles) {
      if (followUps.length >= limit) break
      const blind = Array.isArray(prof?.blindSpotTerms) ? prof.blindSpotTerms.slice(0, 3) : []
      if (!blind.length || (prof?.globalCoherence ?? 0) < 0.65) continue
      const fid = `${tid}-wedge-orth`
      if (seenTracks.has(fid)) continue
      seenTracks.add(fid)
      followUps.push({
        id: fid,
        title: `正交盲区补证：${tid}`,
        question: `${qBase} ${blind.join(' ')}`.trim().slice(0, 200),
        rationale: `Clifford orthogonal rotation: track ${tid} over-aligned with global field (coherence=${prof.globalCoherence}); exploring wedge blind spot [${blind.join(', ')}].`,
        depends_on: [],
      })
    }
  }
  for (const outcome of outcomes) {
    if (followUps.length >= limit) break; const gaps = outcome?.result?.gaps; if (!Array.isArray(gaps) || gaps.length === 0 || !outcome.track) continue; const topGap = String(gaps[0] || '').trim()
    if (!topGap) continue; const trackKey = String(outcome.track.id || ''); if (trackKey && seenTracks.has(trackKey)) continue; if (trackKey) seenTracks.add(trackKey)
    followUps.push({
      id: `${outcome.track.id}-gap`,
      title: `缺口补证：${outcome.track.title}`,
      question: `${outcome.track.question} — 重点核实缺口：${topGap}`,
      rationale: `Targeted follow-up for reported evidence gap: ${topGap.slice(0, 180)}`,
      depends_on: [],
    })
  }
  return followUps
}
