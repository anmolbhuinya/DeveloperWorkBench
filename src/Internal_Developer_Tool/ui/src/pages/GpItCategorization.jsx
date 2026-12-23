import { useState, useEffect, useRef } from 'react'

const STATES = ['PASS', 'FAIL', 'ANY']
const COMPARES = ['N/A', 'R=G', 'R=L', 'G=L', 'R=G=L', 'R!=G', 'R!=L', 'G!=L', 'R!=G=L', 'G!=R=L', 'L!=R=G', 'ALL_DIFFERENT', 'ANY']
const inp = { fontSize: 12, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--border)', background: 'var(--surface)', color: 'var(--text)', fontFamily: 'inherit', boxSizing: 'border-box' }
const lines = t => (t || '').split('\n').map(x => x.trim()).filter(Boolean)
const norm = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase()

// ── classification ─────────────────────────────────────────────────────────────────────────
// ctx = { R, G, L: 'PASS' | 'FAIL' | null (unknown), msg: { R, G, L } (first line of each failure), text: all failure text of the IT }
export function comparisonToken(ctx) {
  const fails = ['R', 'G', 'L'].filter(k => ctx[k] === 'FAIL')
  if (fails.length < 2) return 'N/A'
  const eq = (a, b) => norm(ctx.msg[a]) === norm(ctx.msg[b])
  if (fails.length === 2) return `${fails[0]}${eq(fails[0], fails[1]) ? '=' : '!='}${fails[1]}`
  const rg = eq('R', 'G'), gl = eq('G', 'L'), rl = eq('R', 'L')
  if (rg && gl) return 'R=G=L'
  if (gl) return 'R!=G=L'
  if (rl) return 'G!=R=L'
  if (rg) return 'L!=R=G'
  return 'ALL_DIFFERENT'
}
export function classify(ctx, rules, catalogue) {
  const known = ['R', 'G', 'L'].every(k => ctx[k] === 'PASS' || ctx[k] === 'FAIL')
  const tok = known ? comparisonToken(ctx) : null
  const keyOf = { R: 'regression', G: 'gp', L: 'local' }
  let hit = -1
  for (let i = 0; i < rules.length; i++) {
    const r = rules[i]
    let ok = true
    for (const k of ['R', 'G', 'L']) { const want = String(r[keyOf[k]] || 'ANY').toUpperCase(); if (ctx[k] && want !== 'ANY' && want !== ctx[k]) ok = false }
    if (ok && known && r.failureComparison && r.failureComparison !== 'ANY' && r.failureComparison !== tok) ok = false
    if (ok) { hit = i; break }
  }
  const rule = hit >= 0 ? rules[hit] : null
  const text = (ctx.text || '').toLowerCase()
  const causes = []
  if (rule) for (const rc of catalogue || []) {
    if (!(rule.applicableRootCauseIds || []).includes(rc.id)) continue
    const pats = (rc.exceptionOrMessagePatterns || []).filter(p => p && text.includes(String(p).toLowerCase()))
    if (pats.length) causes.push({ rc, pats })
  }
  causes.sort((a, b) => b.pats.length - a.pats.length)
  return { rule, index: hit, provisional: !known, token: tok, causes }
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
  const [dirty, setDirty] = useState(false)
  const [open, setOpen] = useState(null)
  const [msg, setMsg] = useState(null)
  const fileRef = useRef(null)
  useEffect(() => { setRules(data.rules); setCat(data.catalogue); setDirty(false) }, [data])
  const isRules = sub === 'rules'
  const doc = isRules ? rules : cat
  const listKey = isRules ? 'rules' : 'rootCauses'
  const list = doc[listKey] || []
  const setList = l => { (isRules ? setRules : setCat)({ ...doc, [listKey]: l }); setDirty(true) }
  const upd = (i, patch) => setList(list.map((x, j) => j === i ? { ...x, ...patch } : x))
  const move = (i, d) => { const j = i + d; if (j < 0 || j >= list.length) return; const l = [...list]; [l[i], l[j]] = [l[j], l[i]]; setList(l); setOpen(j) }
  const add = () => {
    if (isRules) { const id = Math.max(0, ...list.map(r => +r.id || 0)) + 1; setList([...list, { id, regression: 'ANY', gp: 'FAIL', local: 'ANY', failureComparison: 'ANY', category: 'New rule', potentialRootCauses: [], recommendedRemediation: [], applicableRootCauseIds: [] }]) }
    else { let n = list.length + 1, id; do { id = 'RC' + String(n++).padStart(3, '0') } while (list.some(r => r.id === id)); setList([...list, { id, category: 'New root cause', exceptionOrMessagePatterns: [], potentialCauses: [], remediation: [] }]) }
    setOpen(list.length)
  }
  const del = i => { if (window.confirm(`Delete "${list[i].category}"?`)) { setList(list.filter((_, j) => j !== i)); setOpen(null) } }
  const save = async () => {
    const r = await (await fetch('/api/tools/gp-it-report/categorization', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules, catalogue: cat }) })).json()
    if (r.ok) { setMsg({ ok: true, t: 'Saved - failed ITs are categorized with this order' }); setDirty(false); onSaved(r) } else setMsg({ ok: false, t: r.error })
  }
  const reset = async () => {
    if (!window.confirm(`Discard your ${isRules ? 'rules' : 'root cause catalogue'} and go back to the shipped defaults?`)) return
    const r = await (await fetch('/api/tools/gp-it-report/categorization', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset: [isRules ? 'rules' : 'catalogue'] }) })).json()
    if (r.ok) { setMsg({ ok: true, t: 'Defaults restored' }); onSaved(r) }
  }
  const importFile = async e => {
    const f = e.target.files?.[0]; e.target.value = ''; if (!f) return
    try {
      let d = JSON.parse(await f.text())
      if (Array.isArray(d)) d = { ...doc, [listKey]: d }
      if (!Array.isArray(d[listKey])) throw new Error(`expected a "${listKey}" list`)
      ;(isRules ? setRules : setCat)(d); setDirty(true); setOpen(null); setMsg({ ok: true, t: `Imported ${d[listKey].length} entries from ${f.name} - press Save to keep them` })
    } catch (er) { setMsg({ ok: false, t: 'Import failed: ' + er.message }) }
  }
  const sel = (v, o, set) => <select value={v} onChange={e => set(e.target.value)} style={inp}>{o.map(x => <option key={x}>{x}</option>)}</select>

  return (
    <div className="card">
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' }}>
        {[['rules', 'Failure Rules'], ['catalogue', 'Root Cause Catalogue']].map(([id, l]) => (
          <button key={id} className={sub === id ? 'btn btn-primary btn-sm' : 'btn btn-sm'} onClick={() => { setSub(id); setOpen(null) }}>{l}</button>
        ))}
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{list.length} {isRules ? 'rules - the order is the priority: the first matching rule decides the category' : 'root causes'}</span>
        <span style={{ flex: 1 }} />
        <button className="btn btn-sm" onClick={add}>＋ Add</button>
        <button className="btn btn-sm" onClick={() => fileRef.current?.click()}>⭱ Import</button>
        <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }} onChange={importFile} />
        <button className="btn btn-sm" onClick={() => download(isRules ? 'gp_it_rules.json' : 'gp_it_root_cause_catalogue.json', doc)}>⭳ Export</button>
        <button className="btn btn-sm" onClick={reset} disabled={isRules ? data.rules_default : data.catalogue_default} title="Restore the shipped defaults">↺ Defaults</button>
        <button className="btn btn-sm btn-primary" onClick={save} disabled={!dirty}>Save{dirty ? ' *' : ''}</button>
      </div>
      {msg && <div style={{ fontSize: 12, marginBottom: 8, color: msg.ok ? '#2e7d32' : '#c62828' }}>{msg.t}</div>}
      {list.map((x, i) => (
        <div key={(x.id ?? i) + '-' + i} style={{ border: '1px solid var(--border)', borderRadius: 8, marginBottom: 6 }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '6px 10px', cursor: 'pointer', flexWrap: 'wrap' }} onClick={() => setOpen(open === i ? null : i)}>
            <span style={{ fontSize: 11, fontWeight: 700, minWidth: 26, textAlign: 'center', borderRadius: 10, border: '1px solid var(--border)' }} title="Priority">{i + 1}</span>
            <span style={{ fontSize: 12, fontWeight: 600, flex: '1 1 300px', minWidth: 0, wordBreak: 'break-word' }}>{x.category}</span>
            {isRules
              ? <span style={{ fontSize: 11, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>R:{x.regression} · G:{x.gp} · L:{x.local} · {x.failureComparison}</span>
              : <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{x.id}</span>}
            <span onClick={e => e.stopPropagation()} style={{ display: 'inline-flex', gap: 4 }}>
              <button className="btn btn-sm" disabled={i === 0} onClick={() => move(i, -1)} title="Higher priority">↑</button>
              <button className="btn btn-sm" disabled={i === list.length - 1} onClick={() => move(i, 1)} title="Lower priority">↓</button>
              <button className="btn btn-sm" onClick={() => del(i)} title="Delete">✕</button>
            </span>
          </div>
          {open === i && (
            <div style={{ padding: 10, borderTop: '1px solid var(--border)', display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                {!isRules && <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Id<br /><input style={{ ...inp, width: 90 }} value={x.id} onChange={e => upd(i, { id: e.target.value })} /></label>}
                <label style={{ fontSize: 11, color: 'var(--text-muted)', flex: 1, minWidth: 260 }}>Category<br /><input style={{ ...inp, width: '100%' }} value={x.category} onChange={e => upd(i, { category: e.target.value })} /></label>
                {isRules && <>
                  <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Regression<br />{sel(x.regression, STATES, v => upd(i, { regression: v }))}</label>
                  <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>GP<br />{sel(x.gp, STATES, v => upd(i, { gp: v }))}</label>
                  <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Local<br />{sel(x.local, STATES, v => upd(i, { local: v }))}</label>
                  <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Failure comparison<br />{sel(x.failureComparison, COMPARES.includes(x.failureComparison) ? COMPARES : [...COMPARES, x.failureComparison], v => upd(i, { failureComparison: v }))}</label>
                </>}
              </div>
              {isRules ? <>
                <Area label="Potential root causes (one per line)" value={(x.potentialRootCauses || []).join('\n')} onChange={v => upd(i, { potentialRootCauses: lines(v) })} />
                <Area label="Recommended remediation (one per line)" value={(x.recommendedRemediation || []).join('\n')} onChange={v => upd(i, { recommendedRemediation: lines(v) })} />
                <label style={{ fontSize: 11, color: 'var(--text-muted)' }}>Applicable root cause ids (comma separated, from the catalogue)
                  <input style={{ ...inp, width: '100%', display: 'block' }} value={(x.applicableRootCauseIds || []).join(', ')} onChange={e => upd(i, { applicableRootCauseIds: e.target.value.split(',').map(t => t.trim()).filter(Boolean) })} /></label>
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
