import { useState, useEffect, useRef, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import CategorizationEditor, { classify } from './GpItCategorization'

const JOB_API = '/api/project-management/sonar-report'
const sel = { fontSize: 12, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--border)', background: 'var(--surface)', color: 'var(--text)' }
const jget0 = async (p, body) => { try { return await (await fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json() } catch { return {} } }
const key = f => `${f.cls}#${f.name}`
const simple = c => (c || '').split('.').pop()
const C = { pass: '#4caf50', same: '#ff9800', diff: '#ab47bc', fail: '#e53935', mute: 'var(--text-muted)' }
const fmtMs = ms => { if (ms == null) return ''; const s = Math.round(ms / 1000); return s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s` }
const norm = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase()
const firstLine = f => ((f.error || '').split('\n').find(l => l.trim()) || (f.stack || '').split('\n').find(l => l.trim()) || '').trim()
// group key: the failure message with long ids / numbers collapsed
const groupKey = f => firstLine(f).replace(/[0-9a-f]{8}-[0-9a-f-]{27}/gi, '<id>').replace(/\d{4,}/g, '<n>') || '(no failure message)'

function download(name, text, type = 'text/plain') {
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text) } catch { const t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select(); try { document.execCommand('copy') } catch { /* ignore */ } document.body.removeChild(t) }
}
function Tools({ name, text }) {
  const [ok, setOk] = useState(false)
  return (
    <span style={{ display: 'inline-flex', gap: 4, flexShrink: 0 }} onClick={e => e.stopPropagation()}>
      <button className="btn btn-sm" style={{ padding: '0 6px', fontSize: 11 }} onClick={() => { copy(text); setOk(true); setTimeout(() => setOk(false), 1200) }}>{ok ? '✔ Copied' : '⧉ Copy'}</button>
      <button className="btn btn-sm" style={{ padding: '0 6px', fontSize: 11 }} onClick={() => download(`${name}.txt`, text)}>⭳ Export</button>
    </span>
  )
}
function Block({ title, text, color, fname }) {
  const [open, setOpen] = useState(true)
  if (!text) return null
  return (
    <div style={{ marginBottom: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 3 }}>
        <span onClick={() => setOpen(o => !o)} style={{ cursor: 'pointer', fontSize: 12, fontWeight: 600, color: color || 'var(--text)', flex: 1 }}>{open ? '▾' : '▸'} {title}</span>
        <Tools name={fname} text={text} />
      </div>
      {open && <pre style={{ margin: 0, padding: '8px 10px', background: '#0d1117', color: '#c9d1d9', borderRadius: 6, fontSize: 11, maxHeight: 340, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
        {text.split('\n').map((ln, i) => <div key={i} style={{ color: /^\s+at\s/.test(ln) ? '#8b949e' : /Exception|Error|Caused by/.test(ln) ? '#ff7b72' : undefined }}>{ln || ' '}</div>)}
      </pre>}
    </div>
  )
}
function RunTerminal({ title, state, ms, text, onAbort, fname }) {
  const ref = useRef(null)
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight }, [text])
  const col = { running: '#ff9800', passed: C.pass, failed: C.fail, aborted: '#ff9800' }[state] || C.mute
  const lc = ln => /BUILD SUCCESS|Tests run:.*Failures: 0, Errors: 0/.test(ln) ? '#3fb950' : /BUILD FAILURE|ERROR|FAIL|Exception/.test(ln) ? '#ff7b72' : /WARN/.test(ln) ? '#e3b341' : /^\$ |\[INFO\] (Running|---|Building)/.test(ln) ? '#79c0ff' : undefined
  return (
    <div style={{ marginBottom: 12, border: '1px solid var(--border)', borderRadius: 8, overflow: 'hidden' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '5px 10px', background: 'var(--surface2)', fontSize: 12, flexWrap: 'wrap' }}>
        <span style={{ fontWeight: 600, minWidth: 0, flex: '1 1 200px', wordBreak: 'break-all' }}>▣ {title}</span>
        <span style={{ color: col, whiteSpace: 'nowrap' }}>{state === 'running' ? '⏳ running' : state === 'passed' ? '✔ passed' : state === 'failed' ? '✖ failed' : state}{ms != null ? ` · ${fmtMs(ms)}` : ''}</span>
        <Tools name={fname} text={text || ''} />
        {state === 'running' && <button className="btn btn-sm" style={{ color: C.fail, borderColor: C.fail, flexShrink: 0 }} onClick={onAbort}>■ Abort</button>}
      </div>
      <pre ref={ref} style={{ margin: 0, padding: '8px 10px', background: '#0d1117', color: '#c9d1d9', fontSize: 11, height: 260, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
        {text ? text.split('\n').map((ln, i) => <div key={i} style={{ color: lc(ln) }}>{ln || ' '}</div>) : 'Starting Maven…'}
      </pre>
    </div>
  )
}

export default function GpItReportPage() {
  const [sp] = useSearchParams()
  const [url, setUrl] = useState(sp.get('url') || localStorage.getItem('gpit.url') || '')
  const [cfg, setCfg] = useState({ report_suffix: '/testReport/api/json', app: 'Payor', scope: 'local', module: '', vm_ip: '' })
  const [showCfg, setShowCfg] = useState(false)
  const [modules, setModules] = useState([])
  const [vms, setVms] = useState([])
  const [apps, setApps] = useState(['Payor'])
  const [rep, setRep] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [selKey, setSelKey] = useState(null)
  const [follow, setFollow] = useState(true)
  const [results, setResults] = useState({})      // 'scope|key' -> { state, ms, reason, job, log }
  const [batch, setBatch] = useState({})
  const [live, setLive] = useState({ job: '', text: '' })
  const [filter, setFilter] = useState('all')
  const [gmode, setGmode] = useState('reason')
  const [openG, setOpenG] = useState({})
  const [mods, setMods] = useState(null)
  const [regUrl, setRegUrl] = useState(localStorage.getItem('gpit.reg') || '')
  const [reg, setReg] = useState(null)       // { 'Class#method': { status, error } } of the regression build
  const [regErr, setRegErr] = useState('')
  const [bgUrl, setBgUrl] = useState(sp.get('bg') || localStorage.getItem('gpit.bg') || '')
  const [bg, setBg] = useState(null)       // Baseline GP: { 'Class#method': { status, error } }
  const [bgErr, setBgErr] = useState('')
  async function loadBg(u) {
    const x = (u ?? bgUrl).trim(); setBgErr('')
    if (!x) { setBg(null); localStorage.removeItem('gpit.bg'); return }
    localStorage.setItem('gpit.bg', x)
    try { const d = await (await fetch('/api/tools/gp-it-report/regression', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: x }) })).json(); if (d.ok) setBg(d.tests); else { setBg(null); setBgErr(d.error || 'Failed') } }
    catch { setBg(null); setBgErr('Could not reach the server.') }
  }
  useEffect(() => { if (rep && bgUrl.trim() && !bg) loadBg() }, [rep])   // eslint-disable-line
  const bgOf = f => bg ? (bg[`${f.cls}#${f.name}`] || null) : undefined
  const bgLine = f => { if (bg == null) return ''; const r = bgOf(f); return !r ? 'Baseline GP: not in the baseline run' : r.status === 'failed' ? `Baseline GP: ${r.error || 'failed'}` : `Baseline GP: ${r.status}` }
  const bgTone = f => { const r = bgOf(f); return r && r.status === 'passed' ? C.pass : r && r.status === 'failed' ? '#00897b' : C.mute }
  const [tab, setTab] = useState('all')
  const [catz, setCatz] = useState(null)      // { rules, catalogue, rules_default, catalogue_default }
  const [openC, setOpenC] = useState({})
  const [conflict, setConflict] = useState(null)   // { kind: 'run'|'open', active, target?, payload? } - another GP IT report is running
  const [act, setAct] = useState({ active: [], pending: [] })
  const [catCfg, setCatCfg] = useState(false)      // rules / catalogue configuration inside the Categorized tab
  useEffect(() => { fetch('/api/tools/gp-it-report/categorization').then(r => r.json()).then(d => d.ok && setCatz(d)).catch(() => {}) }, [])
  async function loadReg(u) {
    const t = (u ?? regUrl).trim(); setRegErr('')
    localStorage.setItem('gpit.reg', t)
    if (!t) { setReg(null); return }
    try { const d = await (await fetch('/api/tools/gp-it-report/regression', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: t }) })).json(); if (d.ok) setReg(d.tests); else { setReg(null); setRegErr(d.error || 'Failed') } }
    catch { setReg(null); setRegErr('Could not reach the server.') }
  }
  useEffect(() => { if (rep && regUrl.trim() && !reg) loadReg() }, [rep])   // eslint-disable-line
  const regOf = f => reg ? (reg[`${f.cls}#${f.name}`] || null) : undefined
  const regLine = f => { if (reg == null) return ''; const r = regOf(f); return !r ? 'Regression: not in the regression run' : r.status === 'failed' ? `Regression: ${r.error || 'failed'}` : `Regression: ${r.status}` }
  const regTone = f => { const r = regOf(f); return r && r.status === 'passed' ? C.pass : r && r.status === 'failed' ? '#7e57c2' : C.mute }
  const repUrl = rep?.url || ''
  const scope = cfg.scope
  const R = k => results[`${scope}|${k}`]
  const running = batch.state === 'running'

  useEffect(() => {
    fetch('/api/tools/gp-it-report/config').then(r => r.json()).then(d => { if (d.ok) setCfg(c => ({ ...c, ...d })) }).catch(() => {})
    fetch('/api/tools/remote-setup/vms').then(r => r.json()).then(d => Array.isArray(d) && setVms(d)).catch(() => {})
    fetch('/api/tools/gp-run/config').then(r => r.json()).then(d => { const a = (d.apps || []).map(x => x.application).filter(Boolean); if (a.length) setApps(a) }).catch(() => {})
  }, [])
  useEffect(() => {
    const vq = cfg.scope === 'remote' ? `?vm_ip=${encodeURIComponent(cfg.vm_ip || '')}` : ''
    fetch(`/api/it/${cfg.scope}/${(cfg.app || 'Payor').toLowerCase()}/config${vq}`).then(r => r.json()).then(d => setModules(d.ok ? d.modules || [] : [])).catch(() => setModules([]))
  }, [cfg.scope, cfg.app, cfg.vm_ip])
  useEffect(() => { if (url.trim()) load(url) }, [])   // eslint-disable-line
  useEffect(() => {
    const a = sp.get('app'); if (!a) return
    const m = apps.find(x => x.toLowerCase() === a.toLowerCase())
    if (m && m !== cfg.app) setCfg(c => ({ ...c, app: m, module: '' }))
  }, [apps, sp])   // eslint-disable-line
  useEffect(() => {
    setMods(null)
    if (!rep || !rep.failed.length) return
    fetch('/api/tools/gp-it-report/locate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ app: cfg.app, classes: [...new Set(rep.failed.map(f => f.cls))] }) })
      .then(r => r.json()).then(d => setMods(d.ok ? d.modules : null)).catch(() => setMods(null))
  }, [rep, cfg.app])

  // server-side run state: polled while a batch runs (the queue itself lives on the server and survives closing the browser)
  const pull = async () => {
    if (!repUrl) return
    try { const d = await (await fetch(`/api/tools/gp-it-report/state?url=${encodeURIComponent(repUrl)}`)).json(); if (d.ok) { setResults(d.results || {}); setBatch(d.batch || {}) } } catch { /* keep */ }
  }
  useEffect(() => { pull() }, [repUrl])   // eslint-disable-line
  useEffect(() => { if (!running) return; const id = setInterval(pull, 2000); return () => clearInterval(id) }, [running, repUrl])   // eslint-disable-line
  // follow the IT that is currently running unless the user picked another one
  const curKey = running && batch.current ? batch.current.split('|').slice(1).join('|') : ''
  useEffect(() => { if (curKey && follow) setSelKey(curKey) }, [curKey, follow])
  // terminal of a running IT
  const selRes = selKey ? R(selKey) : null
  useEffect(() => {
    if (!selRes || selRes.state !== 'running' || !selRes.job) { setLive({ job: '', text: '' }); return }
    let alive = true
    const tick = () => fetch(`${JOB_API}/ai-job/${selRes.job}`).then(r => r.json()).then(d => { if (alive && d.ok) setLive({ job: selRes.job, text: d.output || '' }) }).catch(() => {})
    tick(); const id = setInterval(tick, 2000)
    return () => { alive = false; clearInterval(id) }
  }, [selRes?.state, selRes?.job])   // eslint-disable-line

  const saveCfg = n => { setCfg(n); fetch('/api/tools/gp-it-report/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(n) }).catch(() => {}) }

  const jget = async p => { try { return await (await fetch(p)).json() } catch { return {} } }
  const pollAct = async () => { const d = await jget(`/api/tools/gp-it-report/active?url=${encodeURIComponent(repUrl)}`); if (d.ok) setAct({ active: d.active || [], pending: d.pending || [] }) }
  useEffect(() => { pollAct(); const id = setInterval(pollAct, 4000); return () => clearInterval(id) }, [repUrl])   // eslint-disable-line
  async function load(u, force) {
    const target = (u || url).trim(); if (!target) return
    if (!force) {
      const d = await jget(`/api/tools/gp-it-report/active?url=${encodeURIComponent(target)}`)
      if (d.ok && d.others?.length) { setConflict({ kind: 'open', target, active: d.others, pending: d.pending || [] }); return }
    }
    setBusy(true); setErr(''); setRep(null); setSelKey(null); setResults({}); setBatch({}); setFollow(true)
    try {
      const d = await (await fetch('/api/tools/gp-it-report/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: target }) })).json()
      if (d.ok) { setRep(d); localStorage.setItem('gpit.url', target); if (d.failed.length) setSelKey(key(d.failed[0])) } else setErr(d.error || 'Failed')
    } catch { setErr('Could not reach the server.') }
    setBusy(false)
  }

  const modOf = f => mods ? (mods[f.cls] || '') : (cfg.module || modules[0] || '')
  const absent = f => !!mods && !mods[f.cls]
  const outcome = (f, sc = scope) => {            // for the selected scope (or the given one)
    if (absent(f)) return 'absent'
    const r = results[`${sc}|${key(f)}`]; if (!r || r.state === 'queued') return r ? 'queued' : 'notrun'
    if (r.state === 'running') return 'running'
    if (r.state === 'passed') return 'passed'
    if (r.state === 'aborted') return 'aborted'
    const a = norm(firstLine(f)), b = norm(r.reason)
    return a && b && (a === b || a.includes(b) || b.includes(a)) ? 'same' : 'diff'
  }
  const OUT = { passed: ['Passed', C.pass], same: ['Failed - same reason', C.same], diff: ['Failed - different reason', C.diff], running: ['Running', '#ff9800'], queued: ['Queued', C.mute], aborted: ['Aborted', '#ff9800'], absent: ['Absent locally', C.mute], notrun: ['Not run', C.mute] }

  async function runItems(list) {
    const items = list.filter(f => !absent(f)).map(f => ({ key: key(f), cls: f.cls, method: f.name, module: modOf(f) }))
    if (!items.length) { setErr('Nothing to run - these ITs are absent locally.'); return }
    if (scope === 'remote' && !cfg.vm_ip) { setErr('Choose a remote VM in the configuration first.'); return }
    if (!items.every(i => i.module)) { setErr('Choose a fallback module in the configuration first.'); return }
    setErr(''); setFollow(true)
    const d = await (await fetch('/api/tools/gp-it-report/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: repUrl, app: cfg.app, scope, vm_ip: cfg.vm_ip, items }) })).json()
    if (d.conflict) { setConflict({ kind: 'run', active: d.active, pending: d.pending || [], payload: { url: repUrl, app: cfg.app, scope, vm_ip: cfg.vm_ip, items } }); return }
    if (!d.ok) setErr(d.error || 'Could not start'); else { setBatch({ state: 'running' }); pull(); setTimeout(pull, 1200) }
  }
  // user's decision on a request that collides with a running GP IT report: enqueue it or cancel it - either way show the running report
  async function resolveConflict(enqueue) {
    const c = conflict; setConflict(null); if (!c) return
    const running = c.active[0]
    if (enqueue) {
      let payload = c.payload
      if (c.kind === 'open') {
        const rp = await (await fetch('/api/tools/gp-it-report/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: c.target }) })).json()
        if (!rp.ok) { setErr(rp.error || 'Could not read the report to enqueue'); return }
        const lc = await jget0('/api/tools/gp-it-report/locate', { app: cfg.app, classes: [...new Set(rp.failed.map(f => f.cls))] })
        const items = rp.failed.filter(f => !lc.modules || lc.modules[f.cls]).map(f => ({ key: key(f), cls: f.cls, method: f.name, module: (lc.modules && lc.modules[f.cls]) || cfg.module || modules[0] || '' }))
        if (!items.length) { setErr('Nothing to enqueue - no failed IT of that report exists locally.'); return }
        payload = { url: rp.url, app: cfg.app, scope, vm_ip: cfg.vm_ip, items }
      }
      const d = await jget0('/api/tools/gp-it-report/run', { ...payload, enqueue: true })
      if (!d.ok) { setErr(d.error || 'Could not enqueue'); return }
    }
    setUrl(running.url); load(running.url, true); pollAct()
  }
  async function cancelPending(id) { await jget0('/api/tools/gp-it-report/pending/cancel', { id }); pollAct() }
  const abort = async () => { await fetch('/api/tools/gp-it-report/abort', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: repUrl }) }); pull() }
  const clickRow = k => { setSelKey(k); setFollow(k === curKey) }

  const failed = rep?.failed || []
  const shown = failed.filter(f => {
    const o = outcome(f)
    return filter === 'all' || (filter === 'passed' && o === 'passed') || (filter === 'failed' && (o === 'same' || o === 'diff')) || (filter === 'same' && o === 'same') || (filter === 'diff' && o === 'diff') || (filter === 'notrun' && o === 'notrun') || (filter === 'absent' && o === 'absent')
  })
  const stats = useMemo(() => {
    const ran = failed.filter(f => ['passed', 'same', 'diff'].includes(outcome(f)))
    const pass = ran.filter(f => outcome(f) === 'passed').length
    const ms = failed.reduce((t, f) => t + (R(key(f))?.ms || 0), 0)
    return { ran: ran.length, pass, fail: ran.length - pass, ms }
  }, [failed, results, scope, mods])   // eslint-disable-line
  const groups = useMemo(() => {
    const m = new Map()
    failed.forEach(f => {
      const o = outcome(f)
      const g = gmode === 'reason' ? groupKey(f) : (o === 'passed' ? 'Passed' : o === 'same' ? 'Failed - same reason as GP' : o === 'diff' ? 'Failed - different reason' : o === 'absent' ? 'Absent locally' : o === 'aborted' ? 'Aborted' : 'Not run yet')
      if (!m.has(g)) m.set(g, []); m.get(g).push(f)
    })
    return [...m.entries()].sort((a, b) => b[1].length - a[1].length)
  }, [failed, results, scope, mods, gmode])   // eslint-disable-line

  // categorize every failed IT with the rules; rule order = priority
  const classifyIn = (f, sc) => {
    const rules = catz.rules.rules || [], rcs = catz.catalogue.rootCauses || []
    {
      const r = results[`${sc}|${key(f)}`], rg = regOf(f), bgr = bgOf(f)
      const L = r?.state === 'passed' ? 'PASS' : r?.state === 'failed' ? 'FAIL' : r?.state === 'aborted' ? 'ABORTED' : 'NOT_RUN'
      const st = x => x === undefined || x === null ? 'UNKNOWN' : x.status === 'failed' ? 'FAIL' : x.status === 'passed' ? 'PASS' : 'UNKNOWN'
      const ctx = { R: st(rg), BG: st(bgr), G: 'FAIL', L, msg: { R: rg?.error || '', BG: bgr?.error || '', G: firstLine(f), L: r?.reason || '' }, text: [f.error, (f.stack || '').slice(0, 3000), r?.reason, rg?.error, bgr?.error].join('\n') }
      return classify(ctx, rules, rcs, catz.priority)
    }
  }
  const categorized = useMemo(() => {
    if (!catz) return []
    const by = new Map()
    failed.forEach(f => {
      const c = classifyIn(f, scope)
      const k = c.inconclusive ? 9998 : c.rule ? c.index : 9999
      if (!by.has(k)) by.set(k, { rule: c.rule, index: k, inconclusive: c.inconclusive, items: [] })
      by.get(k).items.push({ f, c })
    })
    return [...by.values()].sort((a, b) => a.index - b.index)
  }, [catz, failed, results, scope, reg, bg])   // eslint-disable-line

  const catOf = useMemo(() => { const m = {}; categorized.forEach(g => g.items.forEach(i => { m[key(i.f)] = g.rule ? g.rule.category : g.inconclusive ? 'Inconclusive' : 'Uncategorized'; m[key(i.f) + '|c'] = i.c })); return m }, [categorized])
  const catName = c => c.rule ? c.rule.category : c.inconclusive ? 'Inconclusive' : 'Uncategorized'
  // remediation of an IT: that of its likely root causes, else the recommended remediation of the matched rule
  const remedOf = c => { const rs = [...new Set((c.causes || []).slice(0, 3).flatMap(x => x.rc.remediation || []))]; return rs.length ? rs : ((c.rule || c.tentative?.rule)?.recommendedRemediation || []) }
  const exportSet = sc => failed.map(f => {
    const L = results[`${sc}|${key(f)}`], Lb = sc === 'remote' ? 'Remote' : 'Local'
    const o = outcome(f, sc), c = catz ? classifyIn(f, sc) : { causes: [], evidence: [] }
    return { class: f.cls, method: f.name, module: mods ? mods[f.cls] || '(absent)' : '', gp_failure: `GP: ${firstLine(f)}`, baseline_gp: bgLine(f), regression: regLine(f), rule: c.rule?.id || c.tentative?.rule?.id || '',
      likely_root_causes: (c.causes || []).slice(0, 3).map(x => `${x.rc.id} ${x.rc.category}`).join('; '), evidence: (c.evidence || []).join('; '), remediation: remedOf(c).join('; '),
      [sc]: L?.state || '', [`${sc}_time`]: fmtMs(L?.ms), [`${sc}_failure`]: L?.reason ? `${Lb}: ${L.reason}` : '', outcome: OUT[o][0],
      group_reason: groupKey(f), category: catz ? catName(c) : '', group_outcome: o === 'passed' ? 'Passed' : o === 'same' ? 'Failed - same reason as GP' : o === 'diff' ? 'Failed - different reason' : o === 'absent' ? 'Absent locally' : o === 'aborted' ? 'Aborted' : 'Not run yet' }
  })
  const exportRows = () => ({ Local: exportSet('local'), Remote: exportSet('remote') })
  async function exportReport(fmt) {
    if (fmt === 'html') {
      // standalone HTML built by the server so it matches the Excel / CSV columns
    }
    const r = await fetch('/api/tools/gp-it-report/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ format: fmt, url: repUrl, bg_url: bgUrl.trim(), reg_url: regUrl.trim(), sets: exportRows() }) })
    const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = `gp_it_report.${fmt}`; a.click()
  }

  const cur = failed.find(f => key(f) === selKey)
  const curRes = cur ? R(key(cur)) : null
  const termText = curRes?.state === 'running' ? live.text : (curRes?.log || '')

  const Badge = ({ f }) => { const o = outcome(f); const [t, c] = OUT[o]; return o === 'notrun' ? null : <span style={{ fontSize: 11, color: c, whiteSpace: 'nowrap', flexShrink: 0 }}>{o === 'passed' ? '✔' : o === 'running' ? '⏳' : ''} {t}</span> }
  const RunBtn = ({ f }) => outcome(f) === 'running'
    ? <button className="btn btn-sm" style={{ color: C.fail, borderColor: C.fail, flexShrink: 0 }} title="Abort this run" onClick={e => { e.stopPropagation(); abort() }}>■</button>
    : <button className="btn btn-sm" style={{ flexShrink: 0 }} disabled={running || absent(f)} title={absent(f) ? 'Test class not found in the local checkout - skipped' : `Run on ${scope}${modOf(f) ? ' (module ' + modOf(f) + ')' : ''}`} onClick={e => { e.stopPropagation(); clickRow(key(f)); runItems([f]) }}>▶</button>
  const rowTint = f => { const o = outcome(f); return o === 'passed' ? C.pass : o === 'same' ? C.same : o === 'diff' ? C.diff : null }
  const Reasons = ({ f }) => {
    const r = R(key(f))
    return (
      <div style={{ fontSize: 11, lineHeight: 1.35 }}>
        <div style={{ color: '#e57373', wordBreak: 'break-word' }}>GP: {firstLine(f) || '—'}</div>
        {bgLine(f) && <div style={{ color: bgTone(f), wordBreak: 'break-word' }}>{bgLine(f)}</div>}
        {regLine(f) && <div style={{ color: regTone(f), wordBreak: 'break-word' }}>{regLine(f)}</div>}
        {r && r.state !== 'passed' && r.reason && <div style={{ color: outcome(f) === 'same' ? C.same : C.diff, wordBreak: 'break-word' }}>{scope === 'remote' ? 'Remote' : 'Local'}: {r.reason}</div>}
      </div>
    )
  }
  const Row = ({ f }) => {
    const k = key(f), r = R(k), t = rowTint(f)
    return (
      <div onClick={() => clickRow(k)} style={{ padding: '8px 10px', borderBottom: '1px solid var(--border)', cursor: 'pointer', borderLeft: `4px solid ${t || 'transparent'}`,
        background: selKey === k ? 'rgba(88,166,255,0.14)' : t ? `${t}14` : 'transparent' }}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span style={{ fontSize: 12, fontWeight: 600, flex: 1, minWidth: 0, wordBreak: 'break-all' }}>{simple(f.cls)}</span>
          {r?.ms != null && r.state !== 'queued' && <span style={{ fontSize: 11, color: C.mute, flexShrink: 0 }}>{fmtMs(r.ms)}</span>}
          <Badge f={f} />
          <RunBtn f={f} />
        </div>
        <div className="mono" style={{ fontSize: 11, color: C.mute, wordBreak: 'break-all' }}>{f.name}</div>
        <Reasons f={f} />
      </div>
    )
  }
  const sumMs = list => list.reduce((t, f) => t + (R(key(f))?.ms || 0), 0)

  return (
    <div style={{ padding: 20, maxWidth: 1400 }}>
      <h2 style={{ marginTop: 0 }}>GP IT Report</h2>
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <input style={{ ...sel, flex: 1, minWidth: 360 }} placeholder="GP job URL, e.g. http://10.192.250.16/job/apache/job/payor-end-to-end/1316"
            value={url} onChange={e => setUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && load()} />
          <button className="btn btn-primary" onClick={() => load()} disabled={busy || !url.trim()}>{busy ? 'Loading…' : 'Get failed ITs'}</button>
          <button className="btn" onClick={() => setShowCfg(v => !v)} title="Configuration">⚙ Config</button>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8 }}>
          <input style={{ ...sel, flex: 1, minWidth: 360 }} placeholder="Baseline GP URL (optional), e.g. http://10.192.250.16/job/apache/job/payor-end-to-end/1332"
            value={bgUrl} onChange={e => setBgUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && loadBg()} />
          <button className="btn" onClick={() => loadBg()} disabled={!bgUrl.trim() && bg == null}>{bg ? '↻ Reload baseline' : 'Add baseline'}</button>
          {bgErr && <span style={{ color: C.fail, fontSize: 12 }}>{bgErr}</span>}
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8 }}>
          <input style={{ ...sel, flex: 1, minWidth: 360 }} placeholder="Parity Regression URL (optional), e.g. http://engsvc-engjen1.headquarters.healthedge.com:8080/job/Payor/.../payer-he-integrations-ora-container/4884"
            value={regUrl} onChange={e => setRegUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && loadReg()} />
          <button className="btn" onClick={() => loadReg()} disabled={!regUrl.trim() && reg == null}>{reg ? '↻ Reload regression' : 'Add regression'}</button>
          {regErr && <span style={{ color: C.fail, fontSize: 12 }}>{regErr}</span>}
        </div>
        {showCfg && (
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--border)', fontSize: 12 }}>
            <label>Report path<br /><input style={{ ...sel, width: 240 }} value={cfg.report_suffix} onChange={e => setCfg({ ...cfg, report_suffix: e.target.value })} onBlur={() => saveCfg(cfg)} /></label>
            <label>Run on<br /><select style={sel} value={cfg.scope} onChange={e => saveCfg({ ...cfg, scope: e.target.value })}><option value="local">Local</option><option value="remote">Remote</option></select></label>
            <label>Application<br /><select style={sel} value={cfg.app} onChange={e => saveCfg({ ...cfg, app: e.target.value, module: '' })}>{apps.map(a => <option key={a}>{a}</option>)}</select></label>
            <label title="Only used when the module of a test class cannot be found automatically">Fallback module<br /><select style={sel} value={cfg.module} onChange={e => saveCfg({ ...cfg, module: e.target.value })}>{[''].concat(modules).map(m => <option key={m} value={m}>{m || (modules[0] ? `${modules[0]} (default)` : '— none configured —')}</option>)}</select></label>
            {cfg.scope === 'remote' && <label>Remote VM<br /><select style={sel} value={cfg.vm_ip} onChange={e => saveCfg({ ...cfg, vm_ip: e.target.value })}>
              <option value="">— select —</option>{vms.map(v => <option key={v.ip} value={v.ip}>{v.name} ({v.ip})</option>)}</select></label>}
          </div>
        )}
      </div>
      {(act.active.length > 0 || act.pending.length > 0) && (
        <div className="card" style={{ marginBottom: 12, fontSize: 12, borderLeft: '4px solid #ff9800' }}>
          {act.active.map(a => <div key={a.url}>⏳ <b>Running</b> GP IT report <a href="#r" onClick={e => { e.preventDefault(); setUrl(a.url); load(a.url, true) }}>{a.url}</a> on {a.scope}{a.vm_ip ? ` (${a.vm_ip})` : ''} - {a.total - a.remaining} of {a.total} done{a.current ? `, now ${simple(a.current.split('#')[0])}#${a.current.split('#')[1]}` : ''}</div>)}
          {act.pending.map(p => <div key={p.id} style={{ marginTop: 4 }}>🕒 <b>Queued</b> <a href="#r" onClick={e => { e.preventDefault(); setUrl(p.url); load(p.url, true) }}>{p.url}</a> - {p.items.length} IT{p.items.length === 1 ? '' : 's'} on {p.scope}
            <button className="btn btn-sm" style={{ marginLeft: 8, color: C.fail, borderColor: C.fail }} onClick={() => cancelPending(p.id)}>✕ Cancel queued request</button></div>)}
        </div>
      )}
      {conflict && (
        <div style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,.5)', zIndex: 1000, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div className="card" style={{ maxWidth: 620, width: '92%', fontSize: 13 }}>
            <h3 style={{ marginTop: 0 }}>A GP IT Report is already running</h3>
            {conflict.active.map(a => <div key={a.url} style={{ marginBottom: 6 }}><div className="mono" style={{ wordBreak: 'break-all' }}>{a.url}</div>
              <div style={{ color: C.mute }}>{a.app} on {a.scope}{a.vm_ip ? ` (${a.vm_ip})` : ''} - {a.total - a.remaining} of {a.total} ITs done, {a.remaining} remaining{a.current ? `; now running ${simple(a.current.split('#')[0])}#${a.current.split('#')[1]}` : ''}</div></div>)}
            {conflict.pending.length > 0 && <div style={{ color: C.mute, marginBottom: 6 }}>{conflict.pending.length} request(s) already queued.</div>}
            <div style={{ margin: '8px 0' }}>New request: <span className="mono" style={{ wordBreak: 'break-all' }}>{conflict.kind === 'open' ? conflict.target : conflict.payload.url}</span>{conflict.kind === 'run' ? ` - run ${conflict.payload.items.length} IT(s) on ${conflict.payload.scope}` : ' - run all its failed ITs'}</div>
            <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
              <button className="btn" onClick={() => resolveConflict(false)}>Cancel request</button>
              <button className="btn btn-primary" onClick={() => resolveConflict(true)}>Enqueue after the running report</button>
            </div>
            <div style={{ fontSize: 11, color: C.mute, marginTop: 6 }}>Either way the running report is shown next. A queued request can be cancelled from the banner.</div>
          </div>
        </div>
      )}
      {err && <div className="alert alert-error">{err}</div>}
      {rep && (
        <>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap', fontSize: 13 }}>
            <span style={{ color: C.fail, fontWeight: 600 }}>{failed.length} failed in GP</span>
            <span style={{ color: C.pass }}>{rep.passed} passed</span>
            <span style={{ color: C.mute }}>{rep.skipped} skipped · {rep.total} total</span>
            <span style={{ flex: 1 }} />
            {(stats.ran > 0 || running) && <span style={{ fontSize: 12 }}>Ran <b>{stats.ran}</b>, Passed <b style={{ color: C.pass }}>{stats.pass}</b>, Failed <b style={{ color: C.fail }}>{stats.fail}</b> on {scope} out of <b>{failed.length}</b>{stats.ms ? ` · ${fmtMs(stats.ms)}` : ''}</span>}
            <select style={sel} value={filter} onChange={e => setFilter(e.target.value)} title={`Filter by the ${scope} run result`}>
              <option value="all">All GP Failed ITs</option><option value="passed">Passed on {scope}</option><option value="failed">Failed on {scope}</option>
              <option value="same">Failed - same reason</option><option value="diff">Failed - different reason</option><option value="notrun">Not run</option><option value="absent">Absent locally</option>
            </select>
            <select style={sel} value="" onChange={e => e.target.value && exportReport(e.target.value)} title="Export the report">
              <option value="">⭳ Export…</option><option value="html">HTML</option><option value="csv">CSV</option><option value="xlsx">Excel</option>
            </select>
            {running
              ? <button className="btn" style={{ color: C.fail, borderColor: C.fail }} onClick={abort}>■ Abort</button>
              : <button className="btn btn-primary" disabled={!failed.length} onClick={() => runItems(shown.length ? shown : failed)}>▶ Run {filter === 'all' ? 'all failed' : 'shown'} ({scope})</button>}
          </div>
          <div style={{ display: 'flex', gap: 14, fontSize: 11, marginBottom: 8, flexWrap: 'wrap', color: C.mute }}>
            <span><b style={{ color: C.pass }}>■</b> passed</span><span><b style={{ color: C.same }}>■</b> failed, same reason as GP</span><span><b style={{ color: C.diff }}>■</b> failed, different reason</span>
          </div>
          {!failed.length ? <div className="card">No failed ITs in this build.</div> : (
            <>
              <div style={{ display: 'flex', gap: 4, marginBottom: 10, borderBottom: '1px solid var(--border)' }}>
                {[['all', 'All GP Failed ITs'], ['groups', 'Grouped Failed ITs'], ['cat', 'Categorized Failed ITs']].map(([id, label]) => (
                  <button key={id} onClick={() => setTab(id)} style={{ background: 'none', border: 'none', cursor: 'pointer', padding: '6px 14px', fontSize: 13, color: 'var(--text)',
                    fontWeight: tab === id ? 700 : 400, borderBottom: tab === id ? '2px solid var(--primary, #58a6ff)' : '2px solid transparent' }}>{label}</button>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
                {tab === 'cat' && catCfg && catz && <div style={{ flex: 1, minWidth: 0 }}>
                  <button className="btn btn-sm" style={{ marginBottom: 8 }} onClick={() => setCatCfg(false)}>← Back to categorized ITs</button>
                  <CategorizationEditor data={catz} onSaved={d => setCatz(d)} /></div>}
                {!(tab === 'cat' && catCfg) && <div style={{ width: tab === 'all' ? 480 : 560, flexShrink: 0 }}>
                {tab === 'all' && <div className="card" style={{ maxHeight: '70vh', overflow: 'auto', padding: 0 }}>
                  {shown.length ? shown.map(f => <Row key={key(f)} f={f} />) : <div style={{ padding: 12, color: C.mute }}>No ITs match the filter.</div>}
                </div>}
                {tab === 'cat' && <div className="card" style={{ maxHeight: '70vh', overflow: 'auto' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
                    <button className="btn btn-sm" title="Categorization rules and root cause catalogue" onClick={() => setCatCfg(true)}>⚙</button>
                    {running
                      ? <button className="btn btn-sm" style={{ color: C.fail, borderColor: C.fail }} onClick={abort}>■ Abort</button>
                      : <button className="btn btn-sm btn-primary" onClick={() => runItems(failed)}>▶ Run all ({scope})</button>}
                  </div>
                  <div style={{ fontSize: 12, color: C.mute, marginBottom: 8 }}>Ordered by rule priority (⚙ to change). An IT moves to its new category once it has been run. Rules use GP, Baseline GP{bg ? '' : ' (add a baseline URL)'}, Regression{reg ? '' : ' (add a regression URL)'} and the {scope} run result{categorized.some(g => g.items.some(i => i.c.provisional)) ? ' - where a result is not available (no URL / not run) the best matching rule is shown.' : '.'}</div>
                  <div style={{ fontSize: 11, color: C.mute, marginBottom: 8 }}><b>R</b> = Regression · <b>BG</b> = Baseline GP · <b>G</b> = GP (failed build) · <b>L</b> = {scope === 'remote' ? 'Remote' : 'Local'} run</div>
                  {categorized.map(g => {
                    const gid = String(g.index), open = openC[gid] !== false
                    const oc = g.items.map(i => outcome(i.f)), nRun = oc.filter(o => o === 'running').length, nPend = oc.filter(o => o === 'queued' || o === 'running').length, nDone = oc.filter(o => ['passed', 'same', 'diff'].includes(o)).length
                    return (
                      <div key={gid} style={{ border: nRun ? '2px solid #ff9800' : '1px solid var(--border)', background: nRun ? 'rgba(255,152,0,0.10)' : undefined, borderRadius: 8, marginBottom: 8 }}>
                        <div onClick={() => setOpenC(o => ({ ...o, [gid]: !open }))} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 10px', cursor: 'pointer', flexWrap: 'wrap' }}>
                          <span>{open ? '▾' : '▸'}</span>
                          <span style={{ fontSize: 11, fontWeight: 700, minWidth: 26, textAlign: 'center', borderRadius: 10, border: '1px solid var(--border)' }}>{g.rule ? g.index + 1 : g.inconclusive ? '⋯' : '?'}</span>
                          <span style={{ flex: '1 1 240px', minWidth: 0, fontSize: 12, fontWeight: 600, wordBreak: 'break-word' }}>{g.rule ? g.rule.category : g.inconclusive ? 'Inconclusive - not every execution has a PASS/FAIL result yet' : 'Uncategorized (no rule matches)'}</span>
                          <span style={{ fontSize: 12 }}>{g.items.length} IT{g.items.length === 1 ? '' : 's'}</span>
                          {nRun > 0 && <span style={{ fontSize: 12, color: '#ff9800', fontWeight: 600 }}>⏳ running</span>}
                          {(nPend > 0 || nDone > 0) && <span style={{ fontSize: 12, color: nPend ? '#ff9800' : C.mute }}>{nPend > 0 ? `${nPend} pending` : 'none pending'}{nDone > 0 ? ` · ${nDone} executed` : ''}</span>}
                          <button className="btn btn-sm" style={{ flexShrink: 0 }} disabled={running} onClick={e => { e.stopPropagation(); runItems(g.items.map(i => i.f)) }}>▶ Run category ({scope})</button>
                        </div>
                        {open && g.rule && <div style={{ padding: '0 12px 8px', fontSize: 11, color: C.mute }}>
                          <div><b>Potential root causes:</b> {(g.rule.potentialRootCauses || []).join(' · ')}</div>
                          <div><b>Recommended remediation:</b> {(g.rule.recommendedRemediation || []).join(' · ')}</div>
                        </div>}
                        {open && g.items.map(({ f, c }) => (
                          <div key={key(f)}>
                            <Row f={f} />
                            <div style={{ padding: '0 12px 6px 14px', fontSize: 11 }}>
                              {c.provisional && <div style={{ color: '#ff9800' }}>{c.inconclusive ? 'INCONCLUSIVE' : 'Best match'} ({c.rule?.id || 'no rule'}) - not available: {c.reason}</div>}
                              {c.evidence.length > 0 && <div style={{ color: C.mute }}>{c.evidence.join(' · ')}</div>}
                              {c.causes.length ? <>Likely: {c.causes.slice(0, 3).map(x => <span key={x.rc.id} title={`Matched: ${x.pats.join(', ')}\n${(x.rc.remediation || []).join('\n')}`} style={{ marginRight: 8, color: '#7e57c2' }}>{x.rc.id} {x.rc.category}</span>)}</> : <span style={{ color: C.mute }}>{c.unknown ? 'unknown - insufficient evidence' : 'no root cause pattern matched - needs investigation'}</span>}
                              {remedOf(c).length > 0 && <div style={{ color: '#2e7d32' }}><b>Remediation:</b> {remedOf(c).join(' · ')}</div>}
                            </div>
                          </div>
                        ))}
                      </div>
                    )
                  })}
                </div>}
                {tab === 'groups' && <div className="card" style={{ maxHeight: '70vh', overflow: 'auto' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8, flexWrap: 'wrap' }}>
                    <select style={sel} value={gmode} onChange={e => setGmode(e.target.value)}>
                      <option value="reason">By GP failure reason</option><option value="outcome">By {scope} execution outcome</option>
                    </select>
                    <span style={{ color: C.mute, fontSize: 12 }}>{groups.length} group{groups.length === 1 ? '' : 's'}</span>
                  </div>
                  {groups.map(([g, list]) => {
                    const open = !!openG[g], done = list.filter(f => ['passed', 'same', 'diff'].includes(outcome(f))), ok = done.filter(f => outcome(f) === 'passed').length
                    return (
                      <div key={g} style={{ border: '1px solid var(--border)', borderRadius: 8, marginBottom: 8 }}>
                        <div onClick={() => setOpenG(o => ({ ...o, [g]: !open }))} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 10px', cursor: 'pointer', flexWrap: 'wrap' }}>
                          <span>{open ? '▾' : '▸'}</span>
                          <span style={{ flex: '1 1 260px', minWidth: 0, fontSize: 12, fontWeight: 600, wordBreak: 'break-word' }}>{gmode === 'reason' ? `GP: ${g}` : g}</span>
                          <span style={{ fontSize: 12 }}>{list.length} IT{list.length === 1 ? '' : 's'}</span>
                          {done.length > 0 && <span style={{ fontSize: 12 }}>Ran {done.length}, <span style={{ color: C.pass }}>Passed {ok}</span>, <span style={{ color: C.fail }}>Failed {done.length - ok}</span></span>}
                          {sumMs(list) > 0 && <span style={{ fontSize: 12, color: C.mute }}>{fmtMs(sumMs(list))}</span>}
                          <button className="btn btn-sm" style={{ flexShrink: 0 }} disabled={running} onClick={e => { e.stopPropagation(); runItems(list) }}>▶ Run group ({scope})</button>
                        </div>
                        {open && list.map(f => <Row key={key(f)} f={f} />)}
                      </div>
                    )
                  })}
                </div>}
                </div>}
                <div className="card" style={{ flex: 1, minWidth: 0, display: tab === 'cat' && catCfg ? 'none' : undefined }}>
                  {cur && (
                    <>
                      <div style={{ fontWeight: 600, wordBreak: 'break-all' }}>{cur.cls}</div>
                      <div className="mono" style={{ fontSize: 12, marginBottom: 6, wordBreak: 'break-all' }}>{cur.name} <span style={{ color: C.fail }}>· GP {cur.status}</span></div>
                      {running && curKey && curKey !== key(cur) && <div style={{ fontSize: 12, marginBottom: 8 }}>Currently running: <a href="#run" onClick={e => { e.preventDefault(); setSelKey(curKey); setFollow(true) }}>{simple(curKey.split('#')[0])}#{curKey.split('#')[1]}</a> — click to show its terminal</div>}
                      {curRes && curRes.state !== 'queued' && <RunTerminal title={`${scope === 'remote' ? 'Remote' : 'Local'} run — ${simple(cur.cls)}#${cur.name}`} state={curRes.state} ms={curRes.ms} text={termText} onAbort={abort} fname={`${simple(cur.cls)}_${cur.name}_${scope}_log`} />}
                      <Block title="GP error" text={cur.error} color={C.fail} fname={`${simple(cur.cls)}_${cur.name}_error`} />
                      <Block title="Stack trace" text={cur.stack} color={C.fail} fname={`${simple(cur.cls)}_${cur.name}_stacktrace`} />
                      <Block title="Standard output" text={cur.stdout} fname={`${simple(cur.cls)}_${cur.name}_stdout`} />
                      <Block title="Standard error" text={cur.stderr} color="#e3b341" fname={`${simple(cur.cls)}_${cur.name}_stderr`} />
                      {!cur.error && !cur.stack && !cur.stdout && !cur.stderr && <div style={{ color: C.mute }}>No details recorded for this test.</div>}
                    </>
                  )}
                </div>
              </div>
            </>
          )}
        </>
      )}
    </div>
  )
}
