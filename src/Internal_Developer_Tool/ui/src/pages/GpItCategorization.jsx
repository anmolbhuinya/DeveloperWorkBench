import { useState, useEffect, useRef } from 'react'

const STATES = ['PASS', 'FAIL', 'ANY']
const groupsText = gs => (gs || []).map(g => g.join(',')).join(' | ')
const parseGroups = s => s.split('|').map(g => g.split(',').map(x => x.trim().toUpperCase()).filter(Boolean)).filter(g => g.length)
const inp = { fontSize: 12, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--border)', background: 'var(--surface)', color: 'var(--text)', fontFamily: 'inherit', boxSizing: 'border-box' }
const lines = t => (t || '').split('\n').map(x => x.trim()).filter(Boolean)
const norm = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase()

// ── classification engine ──────────────────────────────────────────────────────────────────
// ctx = { R, BG, G, L: 'PASS' | 'FAIL' | 'NOT_RUN' | 'ABORTED' | 'UNKNOWN', msg: { R, BG, G, L }, text }
// R = previous merged Regression, BG = Baseline GP, G = Current GP, L = Local IT.
// The steps of the priority document (Rule Priority tab) run in priority order.
export const EXECS = ['R', 'BG', 'G', 'L']
const NAMES = { R: 'Regression', BG: 'Baseline GP', G: 'Current GP', L: 'Local' }
const gkey = gs => gs.map(g => [...g].sort().join(',')).sort().join('|')
function partitionOf(ctx, among) {
  const by = new Map()
  among.forEach(k => { const m = norm(ctx.msg?.[k]); if (!by.has(m)) by.set(m, []); by.get(m).push(k) })
  return [...by.values()]
}
const DEFAULT_STEPS = ['VERIFY_COMPARABILITY', 'BASELINE_GP_VS_CURRENT_GP', 'CURRENT_GP_VS_LOCAL', 'REGRESSION_VS_BASELINE_GP', 'MATCH_ALL_FAILURE_SIGNATURES', 'ROOT_CAUSE_CATALOG', 'REMEDIATION']
  .map((id, i) => ({ priority: i + 1, id, compare: [] }))
function matchRule(ctx, rules, exact) {
  const failing = EXECS.filter(k => ctx[k] === 'FAIL')
  const actual = gkey(partitionOf(ctx, failing))
  let first = -1
  for (let i = 0; i < rules.length; i++) {
    const st = rules[i].statuses || {}
    let ok = true
    for (const k of EXECS) { const want = String(st[k] || 'ANY').toUpperCase(); if (want !== 'ANY' && ctx[k] !== want && (exact || ctx[k] === 'PASS' || ctx[k] === 'FAIL')) ok = false }
    if (!ok) continue
    if (first < 0) first = i
    if (gkey((rules[i].failureSignatureGroups || []).map(g => g.filter(k => failing.includes(k))).filter(g => g.length)) === actual) return i
  }
  return exact ? -1 : first
}
function pairEvidence(ctx, a, b) {
  const sa = ctx[a], sb = ctx[b]
  if (!['PASS', 'FAIL'].includes(sa) || !['PASS', 'FAIL'].includes(sb)) return `${a} vs ${b}: not comparable (${a} ${sa || 'UNKNOWN'}, ${b} ${sb || 'UNKNOWN'})`
  if (sa === 'PASS' && sb === 'PASS') return `${a} and ${b} both PASS`
  if (sa !== sb) return `${sa === 'FAIL' ? a : b} FAILS while ${sa === 'FAIL' ? b : a} PASSES`
  return norm(ctx.msg?.[a]) === norm(ctx.msg?.[b]) ? `${a} and ${b} FAIL with the same signature` : `${a} and ${b} FAIL with different signatures`
}
export function classify(ctx, rules, catalogue, priority) {
  const steps = [...(priority?.evaluationOrder?.length ? priority.evaluationOrder : DEFAULT_STEPS)].sort((x, y) => (x.priority || 0) - (y.priority || 0))
  const okStatus = priority?.statusValues?.length ? priority.statusValues : ['PASS', 'FAIL']
  const out = { rule: null, index: -1, inconclusive: false, reason: '', tentative: null, provisional: false, evidence: [], causes: [], remediation: [], unknown: false }
  for (const s of steps) {
    const cmp = (s.compare || []).filter(k => EXECS.includes(k))
    if (s.id === 'VERIFY_COMPARABILITY') {
      const bad = (cmp.length ? cmp : EXECS).filter(k => !okStatus.includes(ctx[k]))
      if (bad.length) { out.provisional = true; out.reason = `${bad.map(k => `${NAMES[k]} ${ctx[k] || 'UNKNOWN'}`).join(', ')}` }   // best match on the results that are known
    } else if (s.id === 'MATCH_ALL_FAILURE_SIGNATURES') {
      if (out.provisional) { const ti = matchRule(ctx, rules, false); if (ti >= 0) { out.rule = rules[ti]; out.index = ti } else { out.inconclusive = true; out.reason += ' - no rule fits the known results' } }
      else { const i = matchRule(ctx, rules, true); if (i >= 0) { out.rule = rules[i]; out.index = i } else out.reason = 'no rule matches this combination of results and failure signatures' }
    } else if (s.id === 'ROOT_CAUSE_CATALOG') {
      const rule = out.rule || out.tentative?.rule
      const text = (ctx.text || '').toLowerCase()
      if (rule) for (const rc of catalogue || []) {
        if (rule.applicableRootCauseIds && !rule.applicableRootCauseIds.includes(rc.id)) continue
        const pats = (rc.exceptionOrMessagePatterns || []).filter(p => p && text.includes(String(p).toLowerCase()))
        if (pats.length) out.causes.push({ rc, pats })
      }
      out.causes.sort((p, q) => q.pats.length - p.pats.length)
    } else if (s.id === 'REMEDIATION') {
      const rule = out.rule || out.tentative?.rule
      if (!rule && !out.causes.length) out.unknown = true
      else out.remediation = [...(rule?.recommendedRemediation || []), ...((out.causes[0]?.rc.remediation) || [])]
      if (out.inconclusive) out.unknown = true
    } else if (cmp.length === 2) out.evidence.push(pairEvidence(ctx, cmp[0], cmp[1]))
  }
  return out
}

// ── editor ─────────────────────────────────────────────────────────────────────────────────
function download(name, obj) {
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}
function Area({ label, value, onChange, rows = 3 }) {
  return <label style={{ display: 'block', fontSize: 11, color: 'var(--text-muted)' }}>{label}<textarea rows={rows} value={value} onChange={e => onChange(e.target.value)} style={{ ...inp, width: '100%', display: 'block', fontFamily: 'monospace' }} /></label>
}

export default function CategorizationEditor({ data, onSaved }) {
  const [sub, setSub] = useState('rules')
  const [rules, setRules] = useState(data.rules)
  const [cat, setCat] = useState(data.catalogue)
  const [prio, setPrio] = useState(data.priority || { evaluationOrder: [] })
  const [dirty, setDirty] = useState(false)
  const [open, setOpen] = useState(null)
  const [msg, setMsg] = useState(null)
  const fileRef = useRef(null)
  useEffect(() => { setRules(data.rules); setCat(data.catalogue); setPrio(data.priority || { evaluationOrder: [] }); setDirty(false) }, [data])
  const isRules = sub === 'rules', isPrio = sub === 'priority'
  const doc = isRules ? rules : isPrio ? prio : cat
  const listKey = isRules ? 'rules' : isPrio ? 'evaluationOrder' : 'rootCauses'
  const setDoc = isRules ? setRules : isPrio ? setPrio : setCat
  const list = doc[listKey] || []
  const setList = l => { setDoc({ ...doc, [listKey]: isPrio ? l.map((x, j) => ({ ...x, priority: j + 1 })) : l }); setDirty(true) }
  const upd = (i, patch) => setList(list.map((x, j) => j === i ? { ...x, ...patch } : x))
  const move = (i, d) => { const j = i + d; if (j < 0 || j >= list.length) return; const l = [...list]; [l[i], l[j]] = [l[j], l[i]]; setList(l); setOpen(j) }
  const add = () => {
    if (isPrio) setList([...list, { priority: list.length + 1, id: 'NEW_STEP', compare: [], purpose: '' }])
    else if (isRules) { const id = Math.max(0, ...list.map(r => parseInt(String(r.id).replace(/\D/g, '')) || 0)) + 1; setList([...list, { id: 'IT4_' + String(id).padStart(3, '0'), statuses: { R: 'ANY', BG: 'ANY', G: 'FAIL', L: 'ANY' }, failureSignatureGroups: [], category: 'New rule', potentialRootCauses: [], recommendedRemediation: [], diagnosisStatus: 'POTENTIAL' }]) }
    else { let n = list.length + 1, id; do { id = 'RC' + String(n++).padStart(3, '0') } while (list.some(r => r.id === id)); setList([...list, { id, category: 'New root cause', exceptionOrMessagePatterns: [], potentialCauses: [], remediation: [] }]) }
    setOpen(list.length)
  }
  const del = i => { if (window.confirm(`Delete "${list[i].category || list[i].id}"?`)) { setList(list.filter((_, j) => j !== i)); setOpen(null) } }
  const save = async () => {
    const r = await (await fetch('/api/tools/gp-it-report/categorization', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules, catalogue: cat, priority: prio }) })).json()
    if (r.ok) { setMsg({ ok: true, t: 'Saved - failed ITs are categorized with this order' }); setDirty(false); onSaved(r) } else setMsg({ ok: false, t: r.error })
  }
  const reset = async () => {
    if (!window.confirm(`Discard your ${isRules ? 'rules' : isPrio ? 'rule priority' : 'root cause catalogue'} and go back to the shipped defaults?`)) return
    const r = await (await fetch('/api/tools/gp-it-report/categorization', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset: [isRules ? 'rules' : isPrio ? 'priority' : 'catalogue'] }) })).json()
    if (r.ok) { setMsg({ ok: true, t: 'Defaults restored' }); onSaved(r) }
  }
  const importFile = async e => {
    const f = e.target.files?.[0]; e.target.value = ''; if (!f) return
    try {
      let d = JSON.parse(await f.text())
      if (Array.isArray(d)) d = { ...doc, [listKey]: d }
      if (!Array.isArray(d[listKey])) throw new Error(`expected a "${listKey}" list`)
      setDoc(d); setDirty(true); setOpen(null); setMsg({ ok: true, t: `Imported ${d[listKey].length} entries from ${f.name} - press Save to keep them` })
    } catch (er) { setMsg({ ok: false, t: 'Import failed: ' + er.message }) }
  }
  const sel = (v, o, set) => <select value={v} onChange={e => set(e.target.value)} style={inp}>{o.map(x => <option key={x}>{x}</option>)}</select>

  return (
    <div className="card">
      <h3 style={{ margin: '0 0 10px' }}>Classification Engine Rules</h3>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' }}>
        {[['rules', 'Failure Rules'], ['priority', 'Rule Priority'], ['catalogue', 'Root Cause Catalogue']].map(([id, l]) => (
          <button key={id} className={sub === id ? 'btn btn-primary btn-sm' : 'btn btn-sm'} onClick={() => { setSub(id); setOpen(null) }}>{l}</button>
        ))}
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{list.length} {isRules ? 'rules - the order is the priority: the first matching rule decides the category' : isPrio ? 'steps - evaluated in this order by the classification engine' : 'root causes'}</span>
        <span style={{ flex: 1 }} />
        <button className="btn btn-sm" onClick={add}>＋ Add</button>
        <button className="btn btn-sm" onClick={() => fileRef.current?.click()}>⭱ Import</button>
        <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }} onChange={importFile} />
        <button className="btn btn-sm" onClick={() => download(isRules ? 'gp_it_rules.json' : isPrio ? 'gp_it_rule_priority.json' : 'gp_it_root_cause_catalogue.json', doc)}>⭳ Export</button>
        <button className="btn btn-sm" onClick={reset} disabled={isRules ? data.rules_default : isPrio ? data.priority_default : data.catalogue_default} title="Restore the shipped defaults">↺ Defaults</button>
        <button className="btn btn-sm btn-primary" onClick={save} disabled={!dirty}>Save{dirty ? ' *' : ''}</button>
      </div>
      {msg && <div style={{ fontSize: 12, marginBottom: 8, color: msg.ok ? '#2e7d32' : '#c62828' }}>{msg.t}</div>}
      {isPrio && (
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
          <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Status values (comma separated)<br /><input style={{ ...inp, width: 160 }} value={(prio.statusValues || []).join(', ')} onChange={e => { setPrio({ ...prio, statusValues: e.target.value.split(',').map(s => s.trim()).filter(Boolean) }); setDirty(true) }} /></label>
          <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Other statuses<br /><input style={{ ...inp, width: 220 }} value={(prio.otherStatuses || []).join(', ')} onChange={e => { setPrio({ ...prio, otherStatuses: e.target.value.split(',').map(s => s.trim()).filter(Boolean) }); setDirty(true) }} /></label>
          <label style={{ fontSize: 11, color: 'var(--text-muted)', flex: 1, minWidth: 260 }}>Other status handling<br /><input style={{ ...inp, width: '100%' }} value={prio.otherStatusHandling || ''} onChange={e => { setPrio({ ...prio, otherStatusHandling: e.target.value }); setDirty(true) }} /></label>
        </div>)}
      {list.map((x, i) => (
        <div key={(x.id ?? i) + '-' + i} style={{ border: '1px solid var(--border)', borderRadius: 8, marginBottom: 6 }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '6px 10px', cursor: 'pointer', flexWrap: 'wrap' }} onClick={() => setOpen(open === i ? null : i)}>
            <span style={{ fontSize: 11, fontWeight: 700, minWidth: 26, textAlign: 'center', borderRadius: 10, border: '1px solid var(--border)' }} title="Priority">{i + 1}</span>
            <span style={{ fontSize: 12, fontWeight: 600, flex: '1 1 300px', minWidth: 0, wordBreak: 'break-word' }}>{isPrio ? x.id : x.category}</span>
            {isPrio ? <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{(x.compare || []).join(', ')}</span> : isRules
              ? <span style={{ fontSize: 11, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>{['R', 'BG', 'G', 'L'].map(k => `${k}:${(x.statuses || {})[k] || 'ANY'}`).join(' · ')}{(x.failureSignatureGroups || []).length ? ` · ${groupsText(x.failureSignatureGroups)}` : ''}</span>
              : <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{x.id}</span>}
            <span onClick={e => e.stopPropagation()} style={{ display: 'inline-flex', gap: 4 }}>
              <button className="btn btn-sm" disabled={i === 0} onClick={() => move(i, -1)} title="Higher priority">↑</button>
              <button className="btn btn-sm" disabled={i === list.length - 1} onClick={() => move(i, 1)} title="Lower priority">↓</button>
              <button className="btn btn-sm" onClick={() => del(i)} title="Delete">✕</button>
            </span>
          </div>
          {open === i && isPrio && (
            <div style={{ padding: 10, borderTop: '1px solid var(--border)', display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Step id<br /><input style={{ ...inp, width: 260 }} value={x.id || ''} onChange={e => upd(i, { id: e.target.value })} /></label>
                <label style={{ fontSize: 11, color: 'var(--text-muted)', flex: 1, minWidth: 260 }}>Compare (comma separated: R, BG, G, L ...)<br /><input style={{ ...inp, width: '100%' }} defaultValue={(x.compare || []).join(', ')} key={(x.id ?? i) + (x.compare || []).join()} onBlur={e => upd(i, { compare: e.target.value.split(',').map(s => s.trim()).filter(Boolean) })} /></label>
              </div>
              <Area label="Condition" value={x.condition || ''} onChange={v => upd(i, { condition: v })} rows={2} />
              <Area label="Purpose" value={x.purpose || ''} onChange={v => upd(i, { purpose: v })} rows={2} />
              <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>On mismatch<input style={{ ...inp, width: '100%', display: 'block' }} value={x.onMismatch || ''} onChange={e => upd(i, { onMismatch: e.target.value })} /></label>
            </div>
          )}
          {open === i && !isPrio && (
            <div style={{ padding: 10, borderTop: '1px solid var(--border)', display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                {!isRules && <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Id<br /><input style={{ ...inp, width: 90 }} value={x.id} onChange={e => upd(i, { id: e.target.value })} /></label>}
                <label style={{ fontSize: 11, color: 'var(--text-muted)', flex: 1, minWidth: 260 }}>Category<br /><input style={{ ...inp, width: '100%' }} value={x.category} onChange={e => upd(i, { category: e.target.value })} /></label>
                {isRules && <>
                  {[['R', 'Regression'], ['BG', 'Baseline GP'], ['G', 'Current GP'], ['L', 'Local']].map(([k, l]) => (
                    <label key={k} style={{ fontSize: 11, color: 'var(--text-muted)' }}>{l}<br />{sel((x.statuses || {})[k] || 'ANY', STATES, v => upd(i, { statuses: { ...(x.statuses || {}), [k]: v } }))}</label>))}
                  <label style={{ fontSize: 11, color: 'var(--text-muted)' }} title="Executions that fail with the same normalized error share a group, e.g. BG,G | L">Failure signature groups<br />
                    <input style={{ ...inp, width: 180 }} defaultValue={groupsText(x.failureSignatureGroups)} key={(x.id ?? i) + groupsText(x.failureSignatureGroups)} onBlur={e => upd(i, { failureSignatureGroups: parseGroups(e.target.value) })} placeholder="BG,G | L" /></label>
                </>}
              </div>
              {isRules ? <>
                <Area label="Potential root causes (one per line)" value={(x.potentialRootCauses || []).join('\n')} onChange={v => upd(i, { potentialRootCauses: lines(v) })} />
                <Area label="Recommended remediation (one per line)" value={(x.recommendedRemediation || []).join('\n')} onChange={v => upd(i, { recommendedRemediation: lines(v) })} />
              </> : <>
                <Area label="Exception / message patterns (one per line, case-insensitive substring)" value={(x.exceptionOrMessagePatterns || []).join('\n')} onChange={v => upd(i, { exceptionOrMessagePatterns: lines(v) })} />
                <Area label="Potential causes (one per line)" value={(x.potentialCauses || []).join('\n')} onChange={v => upd(i, { potentialCauses: lines(v) })} />
                <Area label="Remediation (one per line)" value={(x.remediation || []).join('\n')} onChange={v => upd(i, { remediation: lines(v) })} />
              </>}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
