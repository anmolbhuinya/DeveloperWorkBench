import { useState, useEffect, useRef } from 'react'

// Schema Relationship Viewer > "Find relationships": pick 2+ tables, see the ranked paths / join tree between them, copy the Oracle JOIN SQL.
// RelView is passed in by ResultTools (avoids a circular import).
const box = { border: '1px solid var(--border)', borderRadius: 6, padding: 8, background: 'var(--surface)' }
const STATUS = { NO_CONNECTION: 'No relationship found between the selected tables.', TIMEOUT: 'Search timed out - partial results shown.', LIMIT_REACHED: 'Path limit reached - more paths exist.', PARTIAL: 'Only some of the tables are connected.' }
// Path validation: execution state / evidence strength colours (kept apart from the relationship-source styling of the diagram)
const VCOL = { STRONG_EVIDENCE: '#2e7d32', MODERATE_EVIDENCE: '#7cb342', LIMITED_EVIDENCE: '#f9a825', NO_MATCHING_RECORDS: '#c62828', INCONCLUSIVE: '#607d8b', FAILED: '#d84315', TIMED_OUT: '#d84315', PARTIALLY_VALIDATED: '#8d6e63', VALIDATING: '#2563eb', NOT_VALIDATED: '#9e9e9e' }
const VLAB = { STRONG_EVIDENCE: 'Strong evidence', MODERATE_EVIDENCE: 'Moderate evidence', LIMITED_EVIDENCE: 'Limited evidence', NO_MATCHING_RECORDS: 'No matching records', INCONCLUSIVE: 'Inconclusive', FAILED: 'Failed', TIMED_OUT: 'Timed out', PARTIALLY_VALIDATED: 'Partially validated', VALIDATING: 'Validating…', NOT_VALIDATED: 'Not validated' }
const vKey = r => !r ? 'NOT_VALIDATED' : r.state === 'VALIDATED' ? (r.evidence || 'LIMITED_EVIDENCE') : r.state === 'NO_MATCHING_RECORDS' ? 'NO_MATCHING_RECORDS' : r.state
const pc = v => v == null ? 'n/a' : v + '%'
const q = (extra) => (extra ? (extra.startsWith('&') ? extra : '&' + extra) : '')

export default function SchemaFinder({ schema, extra = '', RelView, loadCols, startTable = '' }) {
  const [sel, setSel] = useState([]), [text, setText] = useState(''), [sugg, setSugg] = useState([]), [hi, setHi] = useState(0)
  const [inf, setInf] = useState(false), [maxPaths, setMaxPaths] = useState(5), [depth, setDepth] = useState(10), [nbDepth, setNbDepth] = useState(2)
  const [res, setRes] = useState(null), [busy, setBusy] = useState(false), [err, setErr] = useState(''), [pi, setPi] = useState(-1), [picking, setPicking] = useState(-1), [refreshing, setRefreshing] = useState(false)
  const [nb, setNb] = useState(null), [valData, setValData] = useState(false), [edgeSel, setEdgeSel] = useState(null)
  const [cmp, setCmp] = useState(null), [open, setOpen] = useState(true), [stats, setStats] = useState(null), [cfgOpen, setCfgOpen] = useState(false)
  const [val, setVal] = useState({}), [vjob, setVjob] = useState(null), [vmsg, setVmsg] = useState(''), [sortBy, setSortBy] = useState('discovery'), [pvc, setPvc] = useState(null)
  const poll = useRef(null)
  const base = `schema=${encodeURIComponent(schema)}${q(extra)}`
  const tm = useRef(null)

  const loadPvc = () => fetch(`/api/schema/validation/config?${base}`).then(r => r.json()).then(d => d.ok && setPvc(d.settings)).catch(() => {})
  useEffect(() => { loadPvc(); return () => clearTimeout(poll.current) }, [schema, cfgOpen])
  useEffect(() => { fetch(`/api/schema/graph/stats?${base}`).then(r => r.json()).then(d => d.ok ? setStats(d.stats) : setErr(d.error)).catch(() => {}) }, [schema])
  useEffect(() => {                                        // debounced autocomplete over the cached metadata
    clearTimeout(tm.current)
    if (!text.trim()) { setSugg([]); return }
    tm.current = setTimeout(() => fetch(`/api/schema/tables/search?${base}&q=${encodeURIComponent(text)}`).then(r => r.json()).then(d => { setSugg((d.tables || []).filter(t => !sel.includes(t))); setHi(0) }).catch(() => {}), 200)
    return () => clearTimeout(tm.current)
  }, [text, sel])

  const neighbours = async (t, d = nbDepth) => {
    setBusy(true); setErr(''); setRes(null); setNb(null); setPi(-1)
    try {
      const r = await fetch(`/api/schema/neighbours?${base}&table=${encodeURIComponent(t)}&depth=${d}&limit=${maxPaths}${inf ? '&inferred=1' : ''}`).then(r => r.json())
      if (r.ok) setNb(r); else setErr(r.error)
    } catch (e) { setErr('Request failed') }
    setBusy(false)
  }
  useEffect(() => { if (startTable) { setSel([startTable]); neighbours(startTable) } }, [startTable])
  const add = t => { if (t && !sel.includes(t)) setSel([...sel, t]); setText(''); setSugg([]) }
  const key = e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setHi(h => Math.min(h + 1, sugg.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setHi(h => Math.max(h - 1, 0)) }
    else if (e.key === 'Enter') { e.preventDefault(); add(sugg[hi]) }
    else if (e.key === 'Escape') setSugg([])
    else if (e.key === 'Backspace' && !text && sel.length) setSel(sel.slice(0, -1))
  }
  const find = async () => {
    setBusy(true); setErr(''); setRes(null); setNb(null); setPi(-1); setEdgeSel(null)
    try {
      const d = await fetch(`/api/schema/relationships/find?${base}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ schema, tables: sel, include_inferred: inf, validate_data: inf && valData, max_paths: maxPaths, max_depth: depth }) }).then(r => r.json())
      if (d.ok) { setRes(d); setVal({}); setVmsg(''); await loadVal(d.paths); if (pvc && pvc.AUTO_VALIDATE && pvc.VALIDATION_ENABLED) startVal(d.paths.map(p => p.path_id).filter(Boolean)) } else setErr(d.error)
    } catch (e) { setErr('Request failed') }
    setBusy(false)
  }
  const merge = rs => setVal(v => { const n = { ...v }; (rs || []).forEach(r => { if (r && r.path_id) n[r.path_id] = r }); return n })
  const track = async (job, ids) => {                       // incremental: results appear as each path finishes
    setVjob({ id: job, total: ids.length, done: 0 })
    const tick = async () => {
      const d = await fetch(`/api/schema/relationships/validation-status?${base}&job=${job}`).then(r => r.json()).catch(() => null)
      if (!d || !d.ok) { setVjob(null); setVmsg((d && d.error) || 'Lost contact with the validation job'); return }
      merge(d.results.filter(r => !r.queued && r.state !== 'VALIDATING')); setVjob({ id: job, total: d.total, done: d.done, status: d.status })
      if (d.status === 'RUNNING') poll.current = setTimeout(tick, 700)
      else {
        const sm = Object.entries(d.summary || {}).map(([k, n]) => n + ' ' + (VLAB[k] || k).toLowerCase()).join(', ')
        setVmsg((d.status === 'CANCELLED' ? 'Cancelled. ' : 'Validation finished: ') + (sm || 'nothing validated') + (d.skipped.length ? '; ' + d.skipped.length + ' already running' : '') + ' (' + d.seconds + 's).'); setVjob(null)
      }
    }
    tick()
  }
  const startVal = async (ids, force, bulk) => {
    setVmsg(''); if (!ids.length) return
    setVal(v => { const n = { ...v }; ids.forEach(i => { n[i] = { ...(n[i] || {}), path_id: i, state: 'VALIDATING' } }); return n })
    const one = ids.length === 1 && !bulk
    const d = await fetch(`/api/schema/relationships/${one ? 'validate-path' : 'validate-all'}?${base}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(one ? { schema, path_id: ids[0], force: !!force } : { schema, path_ids: ids, force: !!force }) }).then(r => r.json()).catch(() => ({ error: 'Request failed' }))
    if (!d.ok) { setVal(v => { const n = { ...v }; ids.forEach(i => { if (n[i] && n[i].state === 'VALIDATING') n[i] = { path_id: i, state: 'NOT_VALIDATED' } }); return n }); setVmsg(d.error); return }
    if (d.not_started && d.not_started.length) { setVal(v => { const n = { ...v }; d.not_started.forEach(i => { if (n[i] && n[i].state === 'VALIDATING') n[i] = { path_id: i, state: 'NOT_VALIDATED' } }); return n }); setVmsg('Only the first ' + d.path_ids.length + ' path(s) are validated at once (Path validation configuration: MAX_PATHS_TO_VALIDATE).') }
    track(d.job, d.path_ids)
  }
  const cancelVal = () => vjob && fetch(`/api/schema/relationships/validation-cancel?${base}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job: vjob.id }) }).catch(() => {})
  const loadVal = async paths => {                           // earlier results (cached, maybe stale) - never starts a validation
    const ids = paths.map(p => p.path_id).filter(Boolean); if (!ids.length) return
    const d = await fetch(`/api/schema/relationships/validation-results?${base}&path_ids=${ids.join(',')}`).then(r => r.json()).catch(() => null)
    if (d && d.ok) merge(d.results.filter(r => r.state !== 'NOT_VALIDATED'))
  }
  const pick = i => { setPicking(i); setTimeout(() => { setPi(x => x === i ? -1 : i); setTimeout(() => setPicking(-1), 700) }, 60) }          // paint the "loading" state before the diagram is redrawn
  const refresh = async () => {
    if (refreshing) return
    setErr(''); setRefreshing(true)
    const d = await fetch(`/api/schema/graph/refresh?${base}`, { method: 'POST' }).then(r => r.json()).catch(() => ({ error: 'Request failed' }))
    setRefreshing(false)
    if (d.stats) setStats(d.stats); if (d.error) setErr(d.error)
    if (d.error) return
    if (res) find(); else if (nb && sel.length) neighbours(sel[0])          // the shown result is worked out again with the new configuration / graph
  }
  const edgeV = {}                                           // edge id -> its validation (from the paths validated so far); strongest first-come wins
  if (res) res.paths.forEach(p => { const r = val[p.path_id]; if (!r || !r.edges) return; const k = vKey(r); r.edges.forEach(x => { if (x.edge_id != null && !edgeV[x.edge_id]) edgeV[x.edge_id] = { vcolor: VCOL[k], vtitle: (VLAB[k] || k) + ' · ' + pc(x.match_coverage) + ' of ' + x.non_null_child_rows + ' child rows match', pv: x, pvAt: r.validated_at, pvStale: r.stale && r.stale.length } }) })
  const deco = e => edgeV[e.id] ? { ...e, ...edgeV[e.id] } : e
  const shown = nb || res && (pi >= 0 && res.paths[pi] && !res.approximate
    ? (() => { const p = res.paths[pi], ids = new Set(p.tables), eid = new Set(p.edges.map(e => e.id)); return { ...res, nodes: res.nodes.filter(n => ids.has(n.id)), edges: res.edges.filter(e => eid.has(e.id)).map(deco) } })()
    : res && { ...res, edges: res.edges.map(deco) })
  const copy = t => navigator.clipboard && navigator.clipboard.writeText(t)

  return (
    <div style={{ display: 'flex', gap: 10, flex: 1, minHeight: 0 }}>
      <button onClick={() => setOpen(o => !o)} title={open ? 'Collapse the panel' : 'Expand the panel'} style={{ width: 16, border: '1px solid var(--border)', borderRadius: 4, background: 'var(--surface)', color: 'var(--text)', cursor: 'pointer', padding: 0 }}>{open ? '‹' : '›'}</button>
      <div style={{ width: 380, display: open ? 'flex' : 'none', flexDirection: 'column', gap: 8, overflow: 'auto' }}>
        <div style={box}>
          <div style={{ position: 'relative', display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center', border: '1px solid var(--border)', borderRadius: 4, padding: 4 }}>
            {sel.map(t => <span key={t} style={{ background: '#e65100', color: '#fff', borderRadius: 10, padding: '1px 4px 1px 8px', fontSize: 11 }}>{t}<button onClick={() => setSel(sel.filter(x => x !== t))} title="Remove" style={{ border: 'none', background: 'none', cursor: 'pointer', color: '#fff' }}>✕</button></span>)}
            <input value={text} onChange={e => setText(e.target.value)} onKeyDown={key} placeholder={sel.length ? 'Add table…' : 'Type a table name (partial, any case)'} style={{ flex: 1, minWidth: 120, border: 'none', outline: 'none', background: 'transparent', color: 'var(--text)', fontSize: 12 }} />
            {sugg.length > 0 && <div style={{ position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 5, ...box, maxHeight: 200, overflow: 'auto', padding: 2 }}>
              {sugg.map((t, i) => <div key={t} onMouseDown={() => add(t)} onMouseEnter={() => setHi(i)} style={{ padding: '2px 6px', fontSize: 12, cursor: 'pointer', background: i === hi ? 'var(--border)' : 'none' }}>{t}</div>)}
            </div>}
          </div>
          <div style={{ display: 'flex', gap: 6, marginTop: 8, flexWrap: 'wrap', alignItems: 'center', fontSize: 11 }}>
            <label style={{ cursor: 'pointer' }}><input type="checkbox" checked={inf} onChange={e => setInf(e.target.checked)} /> Include Inferred Paths</label>
            <label style={{ cursor: inf ? 'pointer' : 'default', opacity: inf ? 1 : 0.5 }} title="Optional: profiles the inferred relationships on the paths found against real table data (bounded, read-only)"><input type="checkbox" disabled={!inf} checked={inf && valData} onChange={e => setValData(e.target.checked)} /> Validate Inferred Relationships Using Data</label>
            <span>Paths <select value={maxPaths} onChange={e => setMaxPaths(+e.target.value)}>{[1, 3, 5, 10, 20, 50].map(n => <option key={n}>{n}</option>)}</select></span>
            <span>Depth <select value={sel.length === 1 ? nbDepth : depth} onChange={e => (sel.length === 1 ? setNbDepth : setDepth)(+e.target.value)}>{[1, 2, 3, 4, 5, 6, 8, 10, 15, 20].map(n => <option key={n}>{n}</option>)}</select></span>
          </div>
          <div style={{ display: 'flex', gap: 6, marginTop: 8, alignItems: 'center' }}>
            <button className="btn btn-sm btn-primary" disabled={sel.length !== 1 || busy} onClick={() => neighbours(sel[0])} title={sel.length !== 1 ? 'Select exactly one table' : 'Neighbours ranked with the ranking configuration'}>Find Neighbours</button>
            <button className="btn btn-sm btn-primary" disabled={sel.length < 2 || busy} onClick={find} title={sel.length < 2 ? 'Select at least two tables' : ''}>{busy ? 'Searching…' : 'Find Relationships'}</button>
            <button className="btn btn-sm" disabled={sel.length !== 2} onClick={() => setCmp([sel[0], sel[1]])} title="Compare every candidate column mapping between exactly two tables">Compare Candidates</button>
          </div>
          {stats && <div style={{ fontSize: 10, color: 'var(--text-muted)', marginTop: 6 }}>Graph: {stats.tables} tables, {stats.fk_edges} FK, {stats.inferred_edges} inferred, {stats.observed_edges || 0} SQL-observed, {stats.components} groups · built {stats.built.replace('T', ' ')} <button className="btn btn-sm" disabled={refreshing || busy} onClick={refresh}>{refreshing ? '⟳ Refreshing…' : 'Refresh'}</button>{refreshing && <span> rebuilding the relationship graph from the database - this can take a minute</span>} <button className="btn btn-sm" disabled={!sel.length} onClick={() => { setSel([]); setRes(null); setNb(null); setErr('') }}>Clear</button></div>}
          {!stats && <div style={{ marginTop: 6 }}><button className="btn btn-sm" disabled={!sel.length} onClick={() => { setSel([]); setRes(null); setNb(null); setErr('') }}>Clear</button></div>}
        </div>
        {err && <div style={{ color: 'var(--red, #c00)', fontSize: 12 }}>{err}</div>}
        {edgeSel && <EdgeInfo e={edgeSel} onClose={() => setEdgeSel(null)} onCompare={edgeSel.type !== 'FK' ? () => setCmp([edgeSel.from, edgeSel.to]) : null} />}
        {nb && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{nb.status === 'NO_CONNECTION' ? 'This table has no relationships' + (inf ? '.' : ' - try including inferred.') : `Steps: ${nb.steps} · showing the ${nb.shown} closest of ${nb.total} related table(s), ranked by the ranking configuration.`}</div>}
        {res && <div style={{ fontSize: 12 }}>
          {(res.message || STATUS[res.status]) && res.status !== 'OK' && <div style={{ color: 'var(--text-muted)', marginBottom: 4 }}>{res.message || STATUS[res.status]}{res.status === 'TIMEOUT' && ' ' + STATUS.TIMEOUT}</div>}
          {res.warning && <div style={{ color: 'var(--text-muted)' }}>{res.warning}</div>}
          {res.approximate && res.paths.length > 0 && <div style={{ color: 'var(--text-muted)', marginBottom: 4 }}>Approximate join tree (Steiner approximation) for {res.selected.length} tables.</div>}
          {res.paths.length > 0 && <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', marginBottom: 6 }}>
            <button className="btn btn-sm btn-primary" disabled={!!vjob || (pvc && !pvc.VALIDATION_ENABLED)} onClick={() => startVal(res.paths.map(p => p.path_id).filter(Boolean), false, true)} title="Validate the displayed paths against the database (read-only, bounded; the first MAX_PATHS_TO_VALIDATE paths)">Validate All Paths</button>
            {vjob && <button className="btn btn-sm" onClick={cancelVal}>Cancel</button>}
            {vjob && <span style={{ fontSize: 11 }}>⟳ {vjob.done} of {vjob.total} validated…</span>}
            <span style={{ fontSize: 11, marginLeft: 'auto' }} title="Unvalidated paths are listed after the validated ones, in discovery order">Sort <select value={sortBy} onChange={e => setSortBy(e.target.value)}><option value="discovery">Discovery score</option><option value="validation">Validation score</option></select></span>
          </div>}
          {vmsg && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>{vmsg}</div>}
          <style>{'.pf-path:not(.pf-off):hover{border-color:#2563eb!important;box-shadow:0 0 0 2px rgba(37,99,235,.35)} .pf-path:not(.pf-off):hover .pf-pick{background:rgba(37,99,235,.16)} .pf-pick{border:1px dashed #2563eb;border-radius:4px;padding:3px 6px;background:rgba(37,99,235,.06)} .pf-edge:hover{text-decoration:underline;background:rgba(142,36,170,.12)}'}</style>
          {res.paths.map((p, i) => [p, i]).sort((x, y) => sortBy !== 'validation' ? 0 : (((val[y[0].path_id] || {}).score ?? -1) - ((val[x[0].path_id] || {}).score ?? -1))).map(([p, i]) => <div key={i} className={'pf-path' + (res.approximate ? ' pf-off' : '')} style={{ ...box, marginBottom: 6, outline: pi === i ? '2px solid var(--accent, #2563eb)' : 'none', opacity: picking >= 0 && picking !== i ? 0.5 : 1, transform: picking === i ? 'scale(0.98)' : undefined, background: picking === i ? 'rgba(37,99,235,0.2)' : pi === i ? 'rgba(37,99,235,0.08)' : undefined, cursor: res.approximate ? 'default' : picking >= 0 ? 'progress' : 'pointer' }} onClick={() => !res.approximate && picking < 0 && pick(i)}>
            <div className={res.approximate ? '' : 'pf-pick'} title={res.approximate ? '' : 'Click to show this path in the diagram'}><div><b>{res.approximate ? 'Join tree' : 'Path ' + p.rank}</b>{picking === i ? <span style={{ color: 'var(--accent, #2563eb)' }}> ⟳ loading relation…</span> : pi === i ? <span style={{ color: 'var(--accent, #2563eb)' }}> ✓ shown in diagram (click again to show all)</span> : null} · score {p.score.total} <span style={{ color: 'var(--text-muted)' }}>(edges {p.score.edge_weights} + hops {p.score.hop_penalty} + inferred {p.score.inferred_penalty}; {p.score.hops} hop(s))</span></div>
            <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Discovery score {p.score.total} · Validation score {(val[p.path_id] || {}).score != null ? (val[p.path_id].score + (val[p.path_id].stale && val[p.path_id].stale.length ? ' (stale)' : '')) : 'not validated'}</div>
            <div style={{ fontSize: 11, margin: '3px 0' }}>{p.tables.join(' → ')}</div>{!res.approximate && picking !== i && pi !== i && <div style={{ fontSize: 10, color: '#2563eb' }}>👆 Click here to show this path in the diagram</div>}</div>
            {p.many_to_many_via && p.many_to_many_via.length > 0 && <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Possible MANY_TO_MANY via bridge table {p.many_to_many_via.map(t => t.split('.')[1]).join(', ')}</div>}
            {p.edges.map(e => <div key={e.id} className="pf-edge" onClick={ev => { ev.stopPropagation(); setEdgeSel(deco(e)) }} title="Click for the evidence" style={{ cursor: 'pointer', fontSize: 10, color: e.type === 'FK' ? 'inherit' : 'var(--text-muted)' }}>{e.from.split('.')[1]} ({e.label}) {e.to.split('.')[1]} {e.type !== 'FK' && <i>[{e.type}]</i>}</div>)}
            <ValidationBox p={p} r={val[p.path_id]} onRun={force => startVal([p.path_id], force)} disabled={!!vjob || (pvc && !pvc.VALIDATION_ENABLED)} />
            <details onClick={e => e.stopPropagation()}><summary style={{ cursor: 'pointer', fontSize: 11 }}>SQL</summary>
              <pre style={{ fontSize: 10, whiteSpace: 'pre-wrap', margin: '2px 0' }}>{p.sql}</pre><button className="btn btn-sm" onClick={() => copy(p.sql)}>Copy SQL</button></details>
          </div>)}
        </div>}
      </div>
      <div style={{ flex: 1, minWidth: 0, ...box, padding: 0, position: 'relative' }}>
        {picking >= 0 && <div style={{ position: 'absolute', inset: 0, zIndex: 20, background: 'rgba(255,255,255,0.55)', display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'all', cursor: 'progress' }}><div style={{ ...box, fontSize: 13, fontWeight: 600, boxShadow: '0 2px 10px rgba(0,0,0,0.25)' }}><span style={{ display: 'inline-block', animation: 'spin 0.9s linear infinite' }}>⟳</span> Loading the relation for {res && res.paths[picking] ? 'Path ' + res.paths[picking].rank : 'the path'}…</div></div>}
        {shown && shown.nodes && shown.nodes.length ? <RelView key={pi + ':' + (res ? res.paths.length : nb ? 'n' + nb.shown : '') + ':' + sel.join(',')} g={shown} mode="table" markSelected onEdgeClick={setEdgeSel} afterZoom={[{ label: '⚙ Ranking config', title: 'View or edit relationship ranking configuration', onClick: () => setCfgOpen(true) }]} /> : <div style={{ padding: 20, color: 'var(--text-muted)', fontSize: 12 }}>Select two or more tables and click Find Relationships. Only the selected and connecting tables are drawn.<div style={{ marginTop: 8 }}><button className="btn btn-sm" onClick={() => setCfgOpen(true)}>⚙ Ranking config</button></div></div>}
      </div>
      {cmp && <CandidatePanel a={cmp[0]} b={cmp[1]} base={base} onClose={() => setCmp(null)} onChanged={() => { setRes(null); setNb(null); refresh() }} />}
      {cfgOpen && <RankingConfig qs={base} onClose={() => setCfgOpen(false)} onSaved={refresh} />}
    </div>
  )
}

function ValidationBox({ p, r, onRun, disabled }) {
  const k = vKey(r), col = VCOL[k], run = r && r.state === 'VALIDATING', done = r && r.state !== 'NOT_VALIDATED' && !run, stale = r && r.stale && r.stale.length > 0
  const pa = r && r.path, small = { fontSize: 10, margin: '1px 0' }
  return (
    <div onClick={e => e.stopPropagation()} style={{ borderTop: '1px dashed var(--border)', marginTop: 4, paddingTop: 4 }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <button className="btn btn-sm" disabled={disabled || run} onClick={() => onRun(done)} title="Check this exact path against the database (read-only, bounded by the Path validation configuration)">{run ? '⟳ Validating…' : done ? 'Revalidate' : 'Validate Path'}</button>
        <span style={{ fontSize: 10, fontWeight: 700, color: '#fff', background: col, borderRadius: 8, padding: '1px 8px' }} title={r && r.execution ? 'Execution: ' + r.execution : ''}>{VLAB[k] || k}</span>
        {r && r.state && r.state !== 'NOT_VALIDATED' && r.state !== 'VALIDATING' && <span style={{ fontSize: 10, color: 'var(--text-muted)' }}>{r.state}{r.execution ? ' · ' + r.execution : ''}</span>}
        {r && r.cached && <span style={{ fontSize: 10, color: 'var(--text-muted)' }}>(stored result)</span>}
      </div>
      {done && <>
        <div style={small}>Validated {(r.validated_at || '').replace('T', ' ')}{r.duration_seconds != null ? ' · ' + r.duration_seconds + 's' : ''} · {r.mode === 'SAMPLED' ? 'SAMPLED: first ' + r.sample_rows + ' source rows (sample observation, not the whole table)' : r.mode === 'FULL' ? 'FULL: every row' : ''}</div>
        {stale && <div style={{ ...small, color: '#e65100' }}>⚠ Stale - not current evidence: {r.stale.join('; ')}. Click Revalidate.</div>}
        {pa && <div style={small}>Join rows <b>{pa.join_rows}</b> · source coverage <b>{pc(pa.source_coverage)}</b> ({pa.distinct_matched_source ?? 'n/a'} of {pa.eligible_source ?? 'n/a'} eligible{pa.sampled ? ', sampled' : ''}) · target coverage <b>{pc(pa.target_coverage)}</b>{pa.terminals && pa.terminals.length > 2 ? '' : pa.sampled ? ' (needs FULL mode)' : ''} · amplification <b>{pa.amplification ?? 'n/a'}</b></div>}
        {pa && pa.terminals && pa.terminals.length > 2 && <div style={small}>Coverage per table: {pa.terminals.map(t => t.table.split('.')[1] + ' ' + pc(t.coverage)).join(' · ')} · {pa.tables_with_matches} of {pa.terminals.length} selected tables have matching records</div>}
        {r.score != null && <div style={small}>Validation score <b>{r.score}</b> (an evidence indicator, not a probability) · evidence <b>{VLAB[r.evidence] || r.evidence}</b></div>}
        {(r.reasons || []).filter(Boolean).map((x, i) => <div key={i} style={{ ...small, color: '#607d8b' }}>• {x}</div>)}
        {r.error && <div style={{ ...small, color: '#d84315' }}>{r.error}</div>}
        {r.persist_error && <div style={{ ...small, color: '#e65100' }}>{r.persist_error}</div>}
        {(r.notes || []).map((x, i) => <div key={i} style={small}>{x}</div>)}
        {r.edges && r.edges.length > 0 && <details><summary style={{ cursor: 'pointer', fontSize: 10 }}>Edge validation ({r.edges.length})</summary>
          {r.edges.map((x, i) => <div key={i} style={{ ...small, marginLeft: 8 }}><b>{x.child.split('.')[1]}</b> ({x.ccols.join(', ')}) → {x.parent.split('.')[1]} ({x.pcols.join(', ')}): {pc(x.match_coverage)} match · {x.matching_child_rows ?? 0}/{x.non_null_child_rows} child rows · {x.unmatched_child_rows ?? 0} unmatched · conversion {x.conversion.join(', ')}{x.conversion_checked ? ' (' + x.conversion_failed + ' of ' + x.conversion_checked + ' failed)' : ''} · {x.observed_cardinality}{x.sampled ? ' (sample)' : ''}</div>)}
        </details>}
      </>}
    </div>
  )
}

function EdgeInfo({ e, onClose, onCompare }) {
  const v = e.data_validation, ev = e.final_evidence || e.evidence || [], small = { fontSize: 11, margin: '2px 0' }
  const tn = t => t.split('.')[1]
  return (
    <div style={{ ...box, fontSize: 11, borderColor: '#8e24aa' }}>
      <div style={{ display: 'flex' }}><b>{tn(e.to)} → {tn(e.from)}</b><button onClick={onClose} style={{ marginLeft: 'auto', border: 'none', background: 'none', cursor: 'pointer', color: 'var(--text)' }}>✕</button></div>
      <div style={small}>Relationship: <b>{e.type}</b>{e.score != null && <> · inference score <b>{e.final_score != null ? e.final_score + ' (with data; ' + e.final_type + ')' : e.score}</b></>}</div>
      <div style={small}>Join: <code>{e.join}</code></div>
      {e.type !== 'FK' && <div style={small}>Original columns: {e.b_cols.join(', ')} (parent) = {e.a_cols.join(', ')} (child)<br />Normalized: {(e.norm_b || []).join(', ')} = {(e.norm_a || []).join(', ')}</div>}
      <div style={small}>Cardinality (parent → child): <b>{e.type !== 'FK' && e.cardinality_basis === 'INFERRED_METADATA' ? 'Likely ' : ''}{e.cardinality || 'UNKNOWN'}</b> <span style={{ color: 'var(--text-muted)' }}>({(e.cardinality_basis || 'UNKNOWN').toLowerCase().replace('_', ' ')})</span>{e.observed_cardinality && <> · observed in data{v && v.sampled ? ' (sample)' : ''}: <b>{e.observed_cardinality}</b></>}</div>
      {e.datatype_class && <div style={small}>Datatypes: <b>{e.datatype_class}</b>{(e.conv || []).filter(Boolean).length > 0 && <> · conversion {e.conv.filter(Boolean).map(c => c.strategy + ' (' + c.side + ')').join(', ')}</>}{e.requires_validation && ' · needs data validation'}</div>}
      {onCompare && <button className="btn btn-sm" onClick={onCompare}>Compare candidates</button>}
      {e.observed && <div style={{ ...small, borderTop: '1px dashed var(--border)', paddingTop: 3 }}><b>P6Spy evidence</b> ({e.type === 'SQL_OBSERVED' ? 'SQL-observed relationship' : 'also observed in application SQL'})
        <div>Source: {e.observed.source} · validation: {e.observed.validation}{e.observed.join_types && e.observed.join_types.length ? ' · ' + e.observed.join_types.join(', ') + ' join' : ''}</div>
        <div>First observed: {e.observed.first_seen || '-'} · last observed: {e.observed.last_seen || '-'}</div>
        <div>Executions: {e.observed.exec_count} · distinct SQL patterns: {e.observed.patterns}</div>
        {e.obs_tpl && [...(e.obs_tpl.child || []), ...(e.obs_tpl.parent || [])].some(t => t !== '{}') && <div>Conversion kept from the SQL: <code>{e.join}</code></div>}</div>}
      {e.ambiguous_direction && <div style={{ ...small, color: 'var(--text-muted)' }}>Direction is a guess: neither column is a key.</div>}
      <div style={small}><b>Evidence</b></div>
      {ev.map((x, i) => <div key={i} style={{ marginLeft: 8 }}>{x.score != null ? (x.score >= 0 ? '+' : '') + x.score : '•'} {x.note || x.type}</div>)}
      <div style={small}><b>Data validation:</b> {!v ? 'Not performed' : v.status === 'VALIDATED' ? `${v.match_pct}% of ${v.child_rows} child rows match a parent${v.sampled ? ' (SAMPLED - first ' + v.sample_limit + ' rows, not complete coverage)' : ' (complete)'}; ${v.unmatched_rows} unmatched; max ${v.max_children_per_parent} child row(s) per parent` : v.status + (v.error ? ': ' + v.error : v.note ? ': ' + v.note : '')}</div>
      {e.pv && <div style={{ ...small, borderTop: '1px dashed var(--border)', paddingTop: 3 }}><b>Path validation</b> ({(e.pvAt || '').replace('T', ' ')}{e.pvStale ? ' - STALE, revalidate' : ''}){e.pv.sampled ? <span> · sample of {e.pv.sample_rows} child rows</span> : null}
        <div>Match coverage {pc(e.pv.match_coverage)}: {e.pv.matching_child_rows ?? 0} of {e.pv.non_null_child_rows} non-null child rows have a parent · {e.pv.unmatched_child_rows ?? 0} unmatched</div>
        <div>Distinct child values {e.pv.distinct_child_values ?? 0} ({e.pv.distinct_matching_values ?? 0} matching) · parent key unique: {e.pv.parent_unique_declared ? 'declared' : e.pv.parent_unique ? 'observed only' : 'no'}</div>
        <div>Conversion {e.pv.conversion.join(', ')}{e.pv.conversion_checked ? ': ' + e.pv.conversion_failed + ' of ' + e.pv.conversion_checked + ' values failed' : ''}{e.pv.conversion_diagnostics && Object.keys(e.pv.conversion_diagnostics).length ? ' · leading zeros ' + e.pv.conversion_diagnostics.leading_zero_values + ', whitespace ' + e.pv.conversion_diagnostics.whitespace_values + ', negative ' + e.pv.conversion_diagnostics.negative_values + ', decimal ' + e.pv.conversion_diagnostics.decimal_values : ''}</div>
        <div>Cardinality observed: <b>{e.pv.observed_cardinality}</b> · declared / inferred: {e.pv.declared_cardinality}</div></div>}
      {e.type !== 'FK' && <div style={{ ...small, color: 'var(--text-muted)' }}>A heuristic from names, keys and types - it does not prove business meaning.</div>}
    </div>
  )
}

function CandidatePanel({ a, b, base, onClose, onChanged }) {
  const [d, setD] = useState(null), [msg, setMsg] = useState(''), [busy, setBusy] = useState(''), [show, setShow] = useState(null)
  const call = async (url, opt) => { const r = await fetch(url, opt).then(r => r.json()).catch(() => ({ error: 'Request failed' })); if (r.ok) { if (r.candidates) setD(c => ({ ...c, ...(Array.isArray(r.candidates) ? { candidates: r.candidates } : r.candidates) })); return r } setMsg(r.error || 'Failed'); return null }
  const load = () => call(`/api/schema/relationships/candidates?${base}&a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`).then(r => { if (r) setD(r) })
  useEffect(() => { load() }, [a, b])
  const body = (c, extra) => JSON.stringify({ parent: c.parent, pcols: c.pcols, child: c.child, ccols: c.ccols, ...extra })
  const post = (url, c, extra, label) => { setBusy(c.rel_id + label); setMsg(''); return call(`${url}?${base}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body(c, extra) }).then(r => { setBusy(''); if (r) { setD(x => ({ ...x, ...r.candidates })); onChanged && label !== 'v' && onChanged() } }) }
  const del = (rid, kind) => call(`/api/schema/relationships/${kind}/${rid}?${base}`, { method: 'DELETE' }).then(r => { if (r) { load(); onChanged && onChanged() } })
  const tn = t => t.split('.')[1], cell = { fontSize: 11, padding: '3px 6px', verticalAlign: 'top', borderBottom: '1px solid var(--border)' }
  const list = d ? (d.candidates.candidates || d.candidates) : []
  return (
    <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.45)', zIndex: 3300, display: 'flex', alignItems: 'center', justifyContent: 'center' }} onClick={onClose}>
      <div onClick={e => e.stopPropagation()} style={{ ...box, width: 980, maxWidth: '96vw', maxHeight: '88vh', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center' }}><b>Candidate relationships: {tn(a)} ↔ {tn(b)}</b><button onClick={onClose} style={{ marginLeft: 'auto', border: 'none', background: 'none', cursor: 'pointer', color: 'var(--text)' }}>✕</button></div>
        {msg && <div style={{ color: 'var(--red, #c00)', fontSize: 11 }}>{msg}</div>}
        {!d ? <div>Loading…</div> : <>
          {d.ambiguous && <div style={{ fontSize: 11, color: '#b45309' }}>⚠ More than one mapping is plausible. Validate with data and confirm the correct one before relying on the generated SQL.</div>}
          {!list.length && <div style={{ fontSize: 11 }}>No candidate column mapping found between these tables.</div>}
          {list.length > 0 && <table style={{ borderCollapse: 'collapse', width: '100%' }}>
            <thead><tr>{['Mapping', 'Datatypes', 'Score', 'Status', 'Data validation', ''].map(h => <th key={h} style={{ ...cell, textAlign: 'left' }}>{h}</th>)}</tr></thead>
            <tbody>{list.map(c => { const v = c.data_validation; return <tr key={c.rel_id} style={{ opacity: c.status === 'REJECTED' ? 0.55 : 1 }}>
              <td style={cell}><code>{c.label}</code><div style={{ color: 'var(--text-muted)' }}>parent {tn(c.parent)} → child {tn(c.child)} · {c.cardinality}</div></td>
              <td style={cell}>{c.datatype_class}<div style={{ color: 'var(--text-muted)' }}>{(c.ptypes || []).join(',')} / {(c.ctypes || []).join(',')}{(c.conv || []).filter(Boolean).length > 0 && ' · ' + c.conv.filter(Boolean).map(x => x.strategy).join(',')}</div></td>
              <td style={cell}><b>{c.rank_score}</b></td>
              <td style={cell}><b>{c.classification}</b>{c.status === 'REJECTED' && ' (rejected)'}</td>
              <td style={cell}>{!v ? 'Not validated' : v.status !== 'VALIDATED' ? v.status + (v.error ? ': ' + v.error : '') + ' (unvalidated, not disproven)' : `${v.match_pct}% of ${v.child_rows} child rows match${v.sampled ? ' (sampled)' : ''}; conversion failures ${v.conversion_failure_pct}%; parent unique ${v.parent_unique_pct != null ? v.parent_unique_pct + '%' : 'n/a'}`}</td>
              <td style={{ ...cell, whiteSpace: 'nowrap' }}>
                <button className="btn btn-sm" disabled={!!busy} onClick={() => post('/api/schema/relationships/validate', c, {}, 'v')}>{busy === c.rel_id + 'v' ? 'Validating…' : 'Validate Candidate'}</button>{' '}
                {c.status === 'CONFIRMED' ? <button className="btn btn-sm" onClick={() => del(c.rel_id, 'confirm')}>Remove confirmation</button>
                  : c.status === 'REJECTED' ? <button className="btn btn-sm" onClick={() => del(c.rel_id, 'reject')}>Undo reject</button>
                  : <><button className="btn btn-sm btn-primary" disabled={!!busy} onClick={() => post('/api/schema/relationships/confirm', c, { strategy: ((c.conv || []).find(Boolean) || {}).strategy || 'DIRECT' }, 'c')}>Confirm Relationship</button>{' '}
                    <button className="btn btn-sm" disabled={!!busy} onClick={() => { const r = prompt('Reason (optional)') ; if (r !== null) post('/api/schema/relationships/reject', c, { reason: r }, 'r') }}>Reject Candidate</button></>}{' '}
                <button className="btn btn-sm" onClick={() => setShow({ c, what: 'ev' })}>View Evidence</button>{' '}
                <button className="btn btn-sm" onClick={() => setShow({ c, what: 'sql' })}>View Generated SQL</button>
              </td></tr> })}</tbody></table>}
          {d.explanations && d.explanations.length > 0 && <div style={{ fontSize: 11 }}><b>Why this ranking</b>{d.explanations.map((x, i) => <div key={i} style={{ marginLeft: 8 }}>• {x}</div>)}</div>}
          {show && <div style={{ ...box, fontSize: 11 }}><div style={{ display: 'flex' }}><b>{show.what === 'sql' ? 'Generated SQL' : 'Evidence'}: {show.c.label}</b><button onClick={() => setShow(null)} style={{ marginLeft: 'auto', border: 'none', background: 'none', cursor: 'pointer', color: 'var(--text)' }}>✕</button></div>
            {show.what === 'sql' ? <><pre style={{ whiteSpace: 'pre-wrap', fontSize: 10 }}>{show.c.sql}</pre>{show.c.conversion_ambiguous && <div>⚠ Conversion direction is ambiguous.</div>}{d.ambiguous && <div>⚠ Several mappings are plausible - confirm one first.</div>}<button className="btn btn-sm" onClick={() => navigator.clipboard && navigator.clipboard.writeText(show.c.sql)}>Copy SQL</button></>
              : (show.c.final_evidence || show.c.evidence || []).map((x, i) => <div key={i} style={{ marginLeft: 8 }}>{x.score != null ? (x.score >= 0 ? '+' : '') + x.score : '•'} {x.note || x.type}</div>)}</div>}
        </>}
      </div>
    </div>
  )
}

function ConversionRules({ cfg, setCfg }) {
  const rules = cfg.conv_rules || [], set = (i, k, v) => setCfg({ ...cfg, conv_rules: rules.map((r, j) => j === i ? { ...r, [k]: v } : r) })
  return (
    <div>
      <b style={{ fontSize: 11 }}>Datatype conversion rules</b>
      <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>Predefined strategies only (SAFE_TO_NUMBER, TO_CHAR). Disabled rules make that datatype pair INCOMPATIBLE.</div>
      {rules.map((r, i) => <div key={r.id} style={{ display: 'flex', gap: 6, fontSize: 11, alignItems: 'center' }}>
        <input type="checkbox" checked={!!r.enabled} onChange={e => set(i, 'enabled', e.target.checked)} />
        <span style={{ flex: 1 }}>{r.source} → {r.target} <code>{r.strategy}</code> <span style={{ color: 'var(--text-muted)' }}>{r.description}</span></span>
        penalty <input type="number" min="0" value={r.penalty} onChange={e => set(i, 'penalty', Number(e.target.value))} style={{ width: 55 }} /></div>)}
    </div>
  )
}

function RelationshipLists({ cfg, setCfg }) {
  const rel = (kind, label) => { const list = cfg[kind] || []; return <div><b style={{ fontSize: 11 }}>{label} relationships</b>
    {!list.length && <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>None.</div>}
    {list.map(r => <div key={r.id} style={{ fontSize: 11, display: 'flex', gap: 6, alignItems: 'center' }}><span style={{ flex: 1 }}>{r.parent.split('.')[1]}.{r.pcols.join(',')} ← {r.child.split('.')[1]}.{r.ccols.join(',')}{r.strategy && r.strategy !== 'DIRECT' ? ' (' + r.strategy + ')' : ''}</span>
      <button className="btn btn-sm" title="Delete" onClick={() => { if (confirm(`Delete the ${label.toLowerCase()} relationship ${r.parent.split('.')[1]}.${r.pcols.join(',')} ← ${r.child.split('.')[1]}.${r.ccols.join(',')}?`)) setCfg({ ...cfg, [kind]: list.filter(x => x.id !== r.id) }) }}>✕</button></div>)}</div> }
  return <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>{rel('confirmed', 'Confirmed')}{rel('rejected', 'Rejected')}</div>
}

function ListEditor({ items, onChange, label, hint }) {
  const [add, setAdd] = useState('')
  const set = (i, v) => onChange(items.map((x, j) => j === i ? v.toUpperCase() : x))
  const push = () => { const v = add.trim().toUpperCase(); if (v && !items.includes(v)) onChange([...items, v]); setAdd('') }
  return (
    <div>
      <b style={{ fontSize: 11 }}>{label}</b>{hint && <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>{hint}</div>}
      {items.map((x, i) => <div key={i} style={{ display: 'flex', gap: 6, marginTop: 2 }}>
        <input style={{ fontSize: 11, flex: 1 }} value={x} onChange={e => set(i, e.target.value)} />
        <button className="btn btn-sm" title="Delete" onClick={() => { if (confirm(`Delete "${x}" from ${label}?`)) onChange(items.filter((_, j) => j !== i)) }}>✕</button></div>)}
      <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
        <input style={{ fontSize: 11, flex: 1 }} placeholder="Add a name and press Enter" value={add} onChange={e => setAdd(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') push() }} />
        <button className="btn btn-sm" onClick={push}>+ Add</button></div>
    </div>
  )
}

const PV_FIELDS = [
  ['VALIDATION_ENABLED', 'bool', 'Validation enabled', 'Turn path validation on / off.'],
  ['AUTO_VALIDATE', 'bool', 'Automatic validation', 'Validate paths right after discovery. Default OFF: validation runs only when you click Validate Path / Validate All Paths.'],
  ['VALIDATION_MODE', 'mode', 'Validation mode', 'SAMPLED examines the first N rows of the source table (a sample observation, not the whole table); FULL examines every row and can be slow.'],
  ['MAX_SAMPLE_ROWS', 'num', 'Maximum sample rows', 'Source / child rows examined in SAMPLED mode (100 - 10,000,000).'],
  ['MAX_QUERY_SECONDS', 'num', 'Query timeout (seconds)', 'Client call timeout for each validation query.'],
  ['MAX_VALIDATION_SECONDS', 'num', 'Maximum time per path (seconds)', 'All queries of one path together.'],
  ['MAX_CONCURRENT_VALIDATIONS', 'num', 'Maximum concurrent validations', 'Paths querying Oracle at the same time (1 - 8).'],
  ['MAX_PATHS_TO_VALIDATE', 'num', 'Maximum paths per Validate All', 'Paths validated by one Validate All Paths click.'],
  ['CACHE_VALIDATION_RESULTS', 'bool', 'Cache validation results', 'Reuse a stored result instead of querying again.'],
  ['CACHE_EXPIRY_HOURS', 'num', 'Result expiry (hours)', 'Older results are shown as stale.'],
  ['STRONG_EVIDENCE_MIN_COVERAGE', 'num', 'STRONG_EVIDENCE: minimum source coverage %', 'Evidence classification thresholds (execution status is separate).'],
  ['MODERATE_EVIDENCE_MIN_COVERAGE', 'num', 'MODERATE_EVIDENCE: minimum source coverage %', ''],
  ['LIMITED_EVIDENCE_MIN_COVERAGE', 'num', 'LIMITED_EVIDENCE: minimum source coverage %', 'Below this (or no join rows) = NO_MATCHING_RECORDS.'],
  ['HIGH_AMPLIFICATION_FACTOR', 'num', 'Join amplification with full penalty', 'Amplification at which JOIN_AMPLIFICATION_PENALTY applies fully (diagnostic, not a verdict).'],
]

function PathValidationPanel({ cfg, setCfg }) {
  const s = cfg.pv_settings || {}, w = cfg.pv_weights || []
  const set = (k, v) => setCfg({ ...cfg, pv_settings: { ...s, [k]: v } })
  const setW = (m, k, v) => setCfg({ ...cfg, pv_weights: w.map(x => x.metric === m ? { ...x, [k]: v } : x) })
  return (
    <div style={{ fontSize: 11 }}>
      <b>Path validation configuration</b>
      <div style={{ color: 'var(--text-muted)', margin: '2px 0 6px' }}>Read-only checks of a discovered path against the real rows. Zero matches never remove a relationship. Excel sheets PathValidationSettings and PathValidationWeights.</div>
      {PV_FIELDS.map(([k, t, label, hint]) => <div key={k} style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 3 }} title={hint}>
        <span style={{ flex: 1 }}>{label}<span style={{ color: 'var(--text-muted)' }}> ({k})</span></span>
        {t === 'bool' ? <input type="checkbox" checked={!!s[k]} onChange={e => set(k, e.target.checked)} />
          : t === 'mode' ? <select value={s[k]} onChange={e => set(k, e.target.value)}><option>SAMPLED</option><option>FULL</option></select>
          : <input type="number" min="0" value={s[k]} onChange={e => set(k, e.target.value)} style={{ width: 100 }} />}
      </div>)}
      <div style={{ marginTop: 8 }}><b>Validation scoring weights</b> <span style={{ color: 'var(--text-muted)' }}>(separate from the discovery weights; score 0-100 is an evidence indicator, not a probability)</span></div>
      {w.map(x => <div key={x.metric} style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 3 }} title={x.description}>
        <input type="checkbox" checked={!!x.enabled} onChange={e => setW(x.metric, 'enabled', e.target.checked)} /><span style={{ flex: 1 }}>{x.metric}<span style={{ color: 'var(--text-muted)' }}> - {x.description}</span></span>
        <input type="number" min="0" step="1" value={x.weight} onChange={e => setW(x.metric, 'weight', e.target.value)} style={{ width: 80 }} />
      </div>)}
    </div>
  )
}

function P6Panel({ cfg, setCfg, qs, onGraphChanged }) {
  const [st, setSt] = useState(null), [msg, setMsg] = useState(''), [busy, setBusy] = useState(false)
  const s = cfg.p6spy || { auto: false, log_dir: '', pattern: 'spy.log', interval: 60, include: true }
  const set = (k, v) => setCfg({ ...cfg, p6spy: { ...s, [k]: v } })
  const load = () => fetch('/api/schema/p6spy/status?' + qs).then(r => r.json()).then(d => { if (d.ok) setSt(d); else setMsg(d.error) }).catch(() => {})
  const running = st && st.ingestion.status === 'RUNNING'
  useEffect(() => { load() }, [])
  useEffect(() => { const t = setInterval(load, running ? 1000 : 8000); return () => clearInterval(t) }, [running])
  const scan = async () => {
    setBusy(true); setMsg('')
    const d = await fetch('/api/schema/p6spy/scan?' + qs, { method: 'POST' }).then(r => r.json()).catch(() => ({ error: 'Request failed' }))
    if (!d.ok) setMsg(d.error); await load(); setBusy(false)
  }
  const wasRunning = useRef(false)
  useEffect(() => { if (wasRunning.current && !running) onGraphChanged && onGraphChanged(); wasRunning.current = !!running }, [running])
  const clear = async () => {
    if (!confirm('Clear SQL Evidence?\n\nThis action permanently removes persisted P6Spy relationship evidence.\n\nOracle foreign keys, confirmed relationships, and other inferred relationships will remain unchanged.')) return
    setBusy(true); setMsg('')
    const d = await fetch('/api/schema/p6spy/clear?' + qs, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: true }) }).then(r => r.json()).catch(() => ({ error: 'Request failed' }))
    if (!d.ok) setMsg(d.error); else { setMsg('SQL evidence cleared'); setSt(d); onGraphChanged && onGraphChanged() }
    setBusy(false)
  }
  const row = (k, v) => <div style={{ display: 'flex', gap: 8, fontSize: 11 }}><span style={{ width: 210, color: 'var(--text-muted)' }}>{k}</span><span style={{ flex: 1, wordBreak: 'break-word' }}>{v}</span></div>
  const t = st ? st.totals : {}, ing = st ? st.ingestion : {}, r = ing.result
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <b style={{ fontSize: 11 }}>P6Spy Ingestion Status</b>
      <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>SQL statements captured by P6Spy are parsed (JOIN predicates only, SQL is never executed, no parameter values are stored) and added to the graph as SQL_OBSERVED relationships. Relationships are kept in SQLite and stay available when the log is deleted.</div>
      <div style={{ ...box, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <label style={{ fontSize: 11 }}><input type="checkbox" checked={!!s.auto} onChange={e => set('auto', e.target.checked)} /> Automatic Monitoring <span style={{ color: 'var(--text-muted)' }}>(default OFF; saved with the Save button below)</span></label>
        <label style={{ fontSize: 11 }}>Log directory <input style={{ width: '70%', fontSize: 11 }} value={s.log_dir} placeholder={st ? st.log.dir : ''} onChange={e => set('log_dir', e.target.value)} /> <span style={{ color: 'var(--text-muted)' }}>(empty = the application's P6Spy logs folder)</span></label>
        <label style={{ fontSize: 11 }}>Log filename / pattern <input style={{ width: 160, fontSize: 11 }} value={s.pattern} onChange={e => set('pattern', e.target.value)} /> &nbsp; Scan interval <input type="number" min="5" style={{ width: 70, fontSize: 11 }} value={s.interval} onChange={e => set('interval', e.target.value)} /> seconds</label>
        <label style={{ fontSize: 11 }}><input type="checkbox" checked={!!s.include} onChange={e => set('include', e.target.checked)} /> Include SQL-Observed Relationships in pathfinding</label>
      </div>
      {!st ? <div style={{ fontSize: 11 }}>Loading…</div> : <div style={{ ...box, display: 'flex', flexDirection: 'column', gap: 2 }}>
        {row('Log directory', st.log.dir)}{row('Log pattern', st.log.pattern + (st.log.files.length ? ' (' + st.log.files.map(f => f.name + ' ' + (f.size / 1048576).toFixed(1) + ' MB').join(', ') + ')' : ''))}
        {st.log.warning && <div style={{ fontSize: 11, color: '#b45309' }}>⚠ {st.log.warning}{t.relationships > 0 ? ' - the relationships found earlier are still available.' : ''}</div>}
        {row('Monitoring status', st.monitoring.text)}
        {row('Ingestion status', running ? <span><span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} /> {ing.phase || 'Running'}{ing.progress && ing.progress.statements ? ' - ' + ing.progress.statements.toLocaleString() + ' statements' : ''}</span> : ing.status === 'ERROR' ? <span style={{ color: 'var(--danger, #c62828)' }}>Error: {ing.message}</span> : ing.status === 'CANCELLED' ? 'Cancelled' : 'Idle')}
        {row('Last successful scan', t.last_ok ? t.last_ok.replace('T', ' ') : 'Not yet scanned')}
        {row('Last processed offset', (t.offset || 0).toLocaleString() + ' bytes')}
        {row('SQL statements processed', (t.statements || 0).toLocaleString())}
        {row('Unique SQL patterns', (t.patterns || 0).toLocaleString())}
        {row('SQL relationships discovered', (t.relationships || 0).toLocaleString() + (st.sync ? ` (${st.sync.validated || 0} validated against Oracle metadata, ${(st.sync.unresolved_table || 0) + (st.sync.unresolved_column || 0)} unresolved; ${st.sync.observed_edges || 0} graph edge(s), ${st.sync.observed_attached || 0} on existing FK/confirmed edges)` : ''))}
        {row('Parse failures', (t.failures || 0).toLocaleString() + (t.diagnostics ? ` (+ ${t.diagnostics} unsupported / ambiguous predicate notes)` : ''))}
        {r && ing.mode && row('Last scan', `${ing.mode}: ${r.statements.toLocaleString()} statements, ${r.new_patterns} new patterns, ${r.relationships_new} new / ${r.relationships_updated} updated relationships, ${r.parse_failures} failures, ${(r.duration_ms / 1000).toFixed(1)} s`)}
        {r && r.warnings && r.warnings.length > 0 && <div style={{ fontSize: 11, color: '#b45309' }}>⚠ {r.warnings.join('; ')}</div>}
      </div>}
      {msg && <div style={{ fontSize: 11, color: 'var(--danger, #c62828)' }}>{msg}</div>}
      <div style={{ display: 'flex', gap: 6 }}>
        <button className="btn btn-sm btn-primary" disabled={busy || running} onClick={scan}>{running ? '⟳ Scanning…' : 'Scan Now'}</button>
        <button className="btn btn-sm btn-danger" disabled={busy || running} onClick={clear}>Clear SQL Evidence</button>
      </div>
    </div>
  )
}

function NamingRules({ cfg, setCfg }) {
  const rules = cfg.naming || [], set = (i, k, v) => setCfg({ ...cfg, naming: rules.map((r, j) => j === i ? { ...r, [k]: v } : r) })
  const cell = { fontSize: 11, width: '100%' }
  return (
    <div>
      <b style={{ fontSize: 11 }}>Column naming rules (applied by priority; abbreviations replace whole name parts only)</b>
      <table style={{ width: '100%', fontSize: 11 }}><thead><tr><th>On</th><th>Type</th><th>Pattern</th><th>Replacement</th><th>Prio</th><th>Description</th><th /></tr></thead><tbody>
        {rules.map((r, i) => <tr key={i}>
          <td><input type="checkbox" checked={!!r.enabled} onChange={e => set(i, 'enabled', e.target.checked)} /></td>
          <td><select style={cell} value={r.type} onChange={e => set(i, 'type', e.target.value)}>{['PREFIX', 'ABBREVIATION', 'TOKEN_REPLACEMENT'].map(t => <option key={t}>{t}</option>)}</select></td>
          <td><input style={cell} value={r.pattern} onChange={e => set(i, 'pattern', e.target.value.toUpperCase())} /></td>
          <td><input style={cell} value={r.replacement} disabled={r.type === 'PREFIX'} onChange={e => set(i, 'replacement', e.target.value.toUpperCase())} /></td>
          <td><input style={{ ...cell, width: 44 }} type="number" value={r.priority} onChange={e => set(i, 'priority', +e.target.value)} /></td>
          <td><input style={cell} value={r.description || ''} onChange={e => set(i, 'description', e.target.value)} /></td>
          <td><button className="btn btn-sm" title="Delete rule" onClick={() => { if (confirm(`Delete naming rule ${r.type} "${r.pattern}"${r.replacement ? ' → ' + r.replacement : ''}?`)) setCfg({ ...cfg, naming: rules.filter((_, j) => j !== i) }) }}>✕</button></td></tr>)}
      </tbody></table>
      <button className="btn btn-sm" onClick={() => setCfg({ ...cfg, naming: [...rules, { id: '', type: 'ABBREVIATION', pattern: '', replacement: '', priority: 20, enabled: true, description: '' }] })}>+ Add rule</button>
    </div>
  )
}

function InferenceWeights({ cfg, setCfg }) {
  const ws = cfg.inf_weights || [], set = (i, k, v) => setCfg({ ...cfg, inf_weights: ws.map((r, j) => j === i ? { ...r, [k]: v } : r) })
  return (
    <div>
      <b style={{ fontSize: 11 }}>Inference scoring (heuristic evidence scores, not probabilities; thresholds and data-validation limits are under Parameters)</b>
      {ws.map((w, i) => <div key={w.type} style={{ display: 'flex', gap: 6, fontSize: 11, alignItems: 'center' }} title={w.description}>
        <input type="checkbox" checked={!!w.enabled} onChange={e => set(i, 'enabled', e.target.checked)} /><span style={{ flex: 1 }}>{w.type}</span>
        <input type="number" min="0" value={w.score} onChange={e => set(i, 'score', e.target.value)} style={{ width: 70 }} /></div>)}
    </div>
  )
}

const TABS = [
  { id: 'weights', label: 'Relationship weights', keys: ['weights'], sheet: 'RelationshipWeights' },
  { id: 'params', label: 'Parameters', keys: ['params'], sheet: 'RankingParameters' },
  { id: 'cols', label: 'Excluded columns (inference)', keys: ['col_excl'], sheet: 'ColumnExclusions' },
  { id: 'tabs', label: 'Excluded tables', keys: ['tab_excl'], sheet: 'TableExclusions' },
  { id: 'inf', label: 'Inference scoring', keys: ['inf_weights'], sheet: 'InferenceWeights' },
  { id: 'conv', label: 'Datatype conversion rules', keys: ['conv_rules'], sheet: 'DatatypeConversionRules' },
  { id: 'naming', label: 'Column naming rules', keys: ['naming'], sheet: 'ColumnNamingRules' },
  { id: 'pv', label: 'Path validation', keys: ['pv_settings', 'pv_weights'], sheet: 'PathValidationSettings, PathValidationWeights' },
  { id: 'p6', label: 'P6Spy ingestion', keys: ['p6spy'], sheet: 'P6SpyIngestion' },
  { id: 'rels', label: 'Confirmed / rejected', keys: ['confirmed', 'rejected'], sheet: 'ConfirmedRelationships, RejectedRelationships' },
]

// qs = "schema=..&app=..[&vm_ip=..]": the workbook is specific to the application and the DB schema.
export function RankingConfig({ onClose, onSaved, qs = '' }) {
  const [cfg, setCfg] = useState(null), [defs, setDefs] = useState(null), [msg, setMsg] = useState(''), [path, setPath] = useState(''), [tab, setTab] = useState('weights')
  const url = '/api/schema/ranking/config?' + qs
  const load = () => fetch(url).then(r => r.json()).then(d => { if (d.ok) { setCfg(d.config); setDefs(d.defaults); setPath(d.path || '') } else setMsg(d.error) })
  useEffect(() => { load() }, [])
  const put = async (body, keys) => {
    const d = await fetch(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(r => r.json()).catch(() => ({ error: 'Request failed' }))
    if (d.ok) {
      setCfg(c => { const n = { ...c, meta: d.config.meta }; keys.forEach(k => { n[k] = d.config[k] }); return n })     // other tabs keep their unsaved edits
      setMsg('Saved (version ' + d.config.meta.version + ')'); onSaved && onSaved()
    } else setMsg(d.error)
  }
  const saveTab = t => put(Object.fromEntries(t.keys.map(k => [k, cfg[k]])), t.keys)
  const restore = () => {
    if (!confirm('Restore ALL ranking configuration tabs to the defaults?\nConfirmed and rejected relationships are kept.')) return
    const keys = ['weights', 'params', 'col_excl', 'tab_excl', 'naming', 'inf_weights', 'conv_rules', 'p6spy', 'pv_settings', 'pv_weights']
    put(Object.fromEntries(keys.map(k => [k, defs[k]])), keys)
  }
  const num = (sec, k) => <div key={k} style={{ display: 'flex', gap: 6, fontSize: 11 }}><span style={{ flex: 1 }}>{k}</span><input type="number" step="0.1" min="0" value={cfg[sec][k]} onChange={e => setCfg({ ...cfg, [sec]: { ...cfg[sec], [k]: e.target.value } })} style={{ width: 90 }} /></div>
  const cur = TABS.find(t => t.id === tab)
  return (
    <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.45)', zIndex: 3300, display: 'flex', alignItems: 'center', justifyContent: 'center' }} onClick={onClose}>
      <div onClick={e => e.stopPropagation()} style={{ ...box, width: 860, maxWidth: '96vw', height: '80vh', overflow: 'hidden', display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', flexShrink: 0 }}><b>Relationship ranking configuration</b><button onClick={onClose} style={{ marginLeft: 'auto', border: 'none', background: 'none', cursor: 'pointer', color: 'var(--text)' }}>✕</button></div>
        {!cfg ? <div>{msg || 'Loading…'}</div> : <>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', flexShrink: 0 }}>Version {cfg.meta.version} · {cfg.meta.modified}<br />File: <code style={{ wordBreak: 'break-all' }}>{path}</code></div>
          <div style={{ display: 'flex', gap: 2, flexWrap: 'wrap', borderBottom: '1px solid var(--border)', flexShrink: 0 }}>
            {TABS.map(t => <button key={t.id} className="btn btn-sm" onClick={() => { setTab(t.id); setMsg('') }} style={{ borderBottomLeftRadius: 0, borderBottomRightRadius: 0, fontWeight: tab === t.id ? 700 : 400, background: tab === t.id ? 'var(--accent, #2563eb)' : undefined, color: tab === t.id ? '#fff' : undefined }}>{t.label}</button>)}
          </div>
          <div style={{ fontSize: 10, color: 'var(--text-muted)', flexShrink: 0 }}>Excel sheet: {cur.sheet}</div>
          <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto', paddingRight: 4 }}>
            {tab === 'weights' && <div><b style={{ fontSize: 11 }}>Relationship weights</b>{Object.keys(cfg.weights).map(k => num('weights', k))}</div>}
            {tab === 'params' && <div><b style={{ fontSize: 11 }}>Parameters</b>{Object.keys(cfg.params).map(k => num('params', k))}</div>}
            {tab === 'cols' && <ListEditor label="Excluded columns (inference)" items={cfg.col_excl} onChange={v => setCfg({ ...cfg, col_excl: v })} hint="Columns never used to infer relationships." />}
            {tab === 'tabs' && <ListEditor label="Excluded tables" items={cfg.tab_excl} onChange={v => setCfg({ ...cfg, tab_excl: v })} hint="Tables never used to infer relationships." />}
            {tab === 'inf' && <InferenceWeights cfg={cfg} setCfg={setCfg} />}
            {tab === 'conv' && <ConversionRules cfg={cfg} setCfg={setCfg} />}
            {tab === 'naming' && <NamingRules cfg={cfg} setCfg={setCfg} />}
            {tab === 'pv' && <PathValidationPanel cfg={cfg} setCfg={setCfg} />}
            {tab === 'p6' && <P6Panel cfg={cfg} setCfg={setCfg} qs={qs} onGraphChanged={onSaved} />}
            {tab === 'rels' && <RelationshipLists cfg={cfg} setCfg={setCfg} />}
          </div>
          {msg && <div style={{ fontSize: 11, flexShrink: 0 }}>{msg}</div>}
          <div style={{ display: 'flex', gap: 6, flexShrink: 0, borderTop: '1px solid var(--border)', paddingTop: 8 }}>
            <button className="btn btn-sm btn-primary" onClick={() => saveTab(cur)}>Save</button>
            <button className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={restore}>Restore defaults</button>
          </div>
        </>}
      </div>
    </div>
  )
}
