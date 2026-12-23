import { useState, useEffect, useCallback, useMemo, useRef, Fragment } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { FixVersionBlock } from './SprintPage'

const BASE = '/project-management/engineering-intelligence'
const API = '/api/project-management/ei'
const SLUG = { Epic: 'epic', Feature: 'feature', Story: 'story', Task: 'task', Bug: 'bug', 'Release Stabilization': 'release-stabilization', Other: 'other' }
const STATUS_CLR = { 'Not Started': '#78909c', 'In Progress': '#1e88e5', Completed: '#43a047', Blocked: '#e53935', Skipped: '#8d6e63' }

const field = { boxSizing: 'border-box', padding: '6px 9px', fontSize: 13, background: 'var(--bg)', color: 'var(--text)', border: '1px solid var(--border)', borderRadius: 6, fontFamily: 'inherit' }
const th = { textAlign: 'left', padding: '8px 12px', fontSize: 12, color: 'var(--text-muted)', borderBottom: '2px solid var(--border)', whiteSpace: 'nowrap' }
const td = { padding: '9px 12px', fontSize: 13, borderBottom: '1px solid var(--border)', verticalAlign: 'top' }

const api = async (url, method = 'GET', body) => {
  try {
    const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
    return await r.json()
  } catch { return { ok: false, error: 'Could not reach server' } }
}

let nav2 = () => {}
function Back({ to, label }) {
  const nav = useNavigate()
  return <button className="btn btn-sm" onClick={() => nav(to)} style={{ marginBottom: 12 }}>← {label}</button>
}
function Badge({ status }) {
  return <span style={{ fontSize: 11, fontWeight: 600, color: '#fff', background: STATUS_CLR[status] || '#78909c', borderRadius: 10, padding: '2px 9px', whiteSpace: 'nowrap' }}>{status}</span>
}
function Progress({ done, total }) {
  const pct = total ? Math.round(done / total * 100) : 0
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 150 }}>
      <div style={{ flex: 1, height: 8, background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 5, overflow: 'hidden' }}><div style={{ width: `${pct}%`, height: '100%', background: '#43a047' }} /></div>
      <span style={{ fontSize: 11, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>{done}/{total}</span>
    </div>
  )
}

// ── landing: the tree ────────────────────────────────────────────────────────────────────────────
// one entry per workflow: the main workflow of every work item type, then the other built-in workflows of that type (e.g. Clone Bug Workflow under Bug)
function workflowEntries(cfg) {
  const out = []
  cfg.types.forEach(t => {
    const wf = id => (cfg.workflows.find(w => w.id === id) || {})
    out.push({ key: t.type, type: t, wf: wf(t.workflow), label: t.type === 'Other' ? 'Other' : wf(t.workflow).name || t.type, to: `${BASE}/work-items/${SLUG[t.type]}${t.type === 'Other' ? '' : `?wf=${t.workflow}`}` })
    if (t.type !== 'Other') cfg.workflows.filter(w => w.builtin && w.type === t.type && w.id !== t.workflow).forEach(w =>
      out.push({ key: w.id, type: t, wf: w, label: w.name, to: `${BASE}/work-items/${SLUG[t.type]}?wf=${w.id}`, extra: true }))
  })
  return out
}

function Landing({ cfg }) {
  const nav = useNavigate()
  const link = { background: 'none', border: 'none', color: 'var(--primary)', cursor: 'pointer', fontSize: 14, padding: 0, textAlign: 'left' }
  const wfOf = id => (cfg.workflows.find(w => w.id === id) || {}).name
  const entries = workflowEntries(cfg)
  return (
    <div className="card" style={{ maxWidth: 760 }}>
      <div style={{ fontFamily: 'monospace', fontSize: 14, lineHeight: 2 }}>
        <div>Project Management</div>
        <div style={{ paddingLeft: 18 }}>└─ <b>Engineering Intelligence</b></div>
        <div style={{ paddingLeft: 52 }}>└─ <button style={{ ...link, fontWeight: 700 }} onClick={() => nav(`${BASE}/work-items`)}>Work Item Intelligence</button></div>
        {entries.map((e, i) => (
          <div key={e.key} style={{ paddingLeft: 88 }}>{i === entries.length - 1 ? '└─' : '├─'} <button style={link} onClick={() => nav(e.to)}>{e.label}</button></div>
        ))}
      </div>
      <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 12, lineHeight: 1.7 }}>
        Definitions: <code>{cfg.config_dir}</code><br />Work item state: <code>{cfg.data_dir}</code>
      </div>
    </div>
  )
}

const SPRINT_API = '/api/project-management/sprint'
const APP_SLUG = { PAYOR: 'payor', CLASSIC: 'classic', CONNECTOR: 'connector', ENROLLMENT: 'enrollment', PIK: 'pik' }
const small = { fontSize: 11, padding: '2px 9px' }

// Analytics: time per workflow and per stage (mean / median / min / max over the finished work items)
function fmtMin(m) { if (m == null) return '-'; if (m < 1) return '0 min'; const h = Math.floor(m / 60), r = Math.round(m % 60); return h ? `${h}h ${r}m` : `${r} min` }
function AnalyticsPanel() {
  const [open, setOpen] = useState(false)
  const [d, setD] = useState(null)
  useEffect(() => { if (open) api(`${API}/analytics`).then(r => setD(r.ok ? r : { workflows: [] })) }, [open])
  const cell = { ...td, textAlign: 'right', whiteSpace: 'nowrap' }
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }} onClick={() => setOpen(o => !o)}>
        <b style={{ fontSize: 14 }}>{open ? '▾' : '▸'} Analytics</b>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Mean and median time of each workflow and each stage, from the stages work items have finished</span>
      </div>
      {open && !d && <span className="spinner" />}
      {open && d && d.workflows.map(w => (
        <div key={w.id} style={{ marginTop: 12 }}>
          <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>{w.name} <span style={{ fontWeight: 400, color: 'var(--text-muted)', fontSize: 12 }}>
            — {w.items} work item{w.items === 1 ? '' : 's'} · mean {fmtMin(w.workflow.mean)} · median {fmtMin(w.workflow.median)}</span></div>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>{['Stage', 'Finished', 'Mean', 'Median', 'Min', 'Max'].map((h, i) => <th key={h} style={{ ...th, textAlign: i ? 'right' : 'left' }}>{h}</th>)}</tr></thead>
            <tbody>{w.stages.map(s => (
              <tr key={s.id} style={{ opacity: s.count ? 1 : 0.5 }}>
                <td style={td}>{s.name}{s.muted && <span style={{ marginLeft: 8, fontSize: 11, color: '#8d6e63' }}>🔇 muted</span>}</td>
                <td style={cell}>{s.count}</td><td style={cell}>{fmtMin(s.mean)}</td><td style={cell}>{fmtMin(s.median)}</td><td style={cell}>{fmtMin(s.min)}</td><td style={cell}>{fmtMin(s.max)}</td></tr>))}</tbody>
          </table>
        </div>))}
    </div>
  )
}

// Stage catalog with mute / unmute: work items skip a muted stage (recorded as Skipped, 0 time)
function StagesManager({ cfg, reload }) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const toggle = async s => { await api(`${API}/stage/${s.id}/mute`, 'POST', { muted: !s.muted }); reload() }
  const list = cfg.stages.filter(s => !q || s.name.toLowerCase().includes(q.toLowerCase()))
  const nMuted = cfg.stages.filter(s => s.muted).length
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }} onClick={() => setOpen(o => !o)}>
        <b style={{ fontSize: 14 }}>{open ? '▾' : '▸'} Stages</b>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Mute a stage to skip it in every workflow (recorded as Skipped with 0 time){nMuted ? ` - ${nMuted} muted` : ''}</span>
      </div>
      {open && (
        <div style={{ marginTop: 10 }}>
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Filter stages…" style={{ ...field, width: 260, marginBottom: 8 }} />
          <div style={{ maxHeight: 360, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
            {list.map(s => (
              <div key={s.id} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '5px 10px', borderBottom: '1px solid var(--border)', fontSize: 12, opacity: s.muted ? 0.6 : 1 }}>
                <span style={{ flex: 1, textDecoration: s.muted ? 'line-through' : 'none' }} title={s.description}>{s.name}</span>
                {s.muted && <span style={{ fontSize: 11, color: '#8d6e63', fontWeight: 600 }}>MUTED</span>}
                <button className="btn btn-sm" style={small} onClick={() => toggle(s)}>{s.muted ? '🔈 Unmute' : '🔇 Mute'}</button>
              </div>))}
          </div>
        </div>)}
    </div>
  )
}

// Jira issue type -> work item type (project_config.xlsx, tab router): decides where a Sprint project lands
function RouterEditor() {
  const [d, setD] = useState(null)
  const [rows, setRows] = useState([])
  const [msg, setMsg] = useState('')
  const [open, setOpen] = useState(false)
  useEffect(() => { if (open && !d) api(`${API}/router`).then(r => { if (r.ok) { setD(r); setRows(r.rows) } else setMsg(r.error) }) }, [open])
  const set = (i, k, v) => setRows(rs => rs.map((r, j) => j === i ? { ...r, [k]: v } : r))
  const save = async () => {
    const r = await api(`${API}/router`, 'POST', { rows })
    if (r.ok) { setD(r); setRows(r.rows); setMsg('Saved') } else setMsg(r.error)
    setTimeout(() => setMsg(''), 3000)
  }
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }} onClick={() => setOpen(o => !o)}>
        <b style={{ fontSize: 14 }}>{open ? '▾' : '▸'} Project router</b>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Which work item type / workflow a project created in Sprint &gt; My Stories belongs to, by Jira issue type</span>
      </div>
      {open && !d && !msg && <span className="spinner" />}
      {open && d && (
        <div style={{ marginTop: 10 }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>{['Jira issue type (* = anything else)', 'Work item type', 'Workflow', ''].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{rows.map((r, i) => (
              <tr key={i}>
                <td style={td}><input value={r['Jira Issue Type']} onChange={e => set(i, 'Jira Issue Type', e.target.value)} style={{ ...field, width: '100%' }} /></td>
                <td style={td}><select value={r['Work Item Type']} onChange={e => set(i, 'Work Item Type', e.target.value)} style={field}>{d.types.map(t => <option key={t}>{t}</option>)}</select></td>
                <td style={td}><select value={r['Workflow ID']} onChange={e => set(i, 'Workflow ID', e.target.value)} style={field}>
                  <option value="">(default of the type)</option>{d.workflows.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></td>
                <td style={td}><button className="btn btn-sm btn-danger" style={small} onClick={() => setRows(rs => rs.filter((_, j) => j !== i))} disabled={r['Jira Issue Type'] === '*'}>✕</button></td></tr>))}</tbody>
          </table>
          <div style={{ display: 'flex', gap: 8, marginTop: 8, alignItems: 'center' }}>
            <button className="btn btn-sm" onClick={() => setRows(rs => [...rs, { 'Jira Issue Type': '', 'Work Item Type': 'Task', 'Workflow ID': '' }])}>＋ Add issue type</button>
            <button className="btn btn-sm btn-primary" onClick={save}>Save</button>
            {msg && <span style={{ fontSize: 12, color: msg === 'Saved' ? '#2e7d32' : '#c62828' }}>{msg}</span>}
            <span style={{ fontSize: 11, color: 'var(--text-muted)', marginLeft: 'auto' }}>{d.file}</span>
          </div>
        </div>)}
    </div>
  )
}

// Repo branch rules (repo_branch_rule.xlsx, tab rule): application and branch name pattern per Jira prefix / ticket type
function RulesEditor({ onSaved, itemKey, issueType }) {
  const [d, setD] = useState(null)
  const [all, setAll] = useState(false)
  const [rows, setRows] = useState([])
  const [msg, setMsg] = useState('')
  useEffect(() => { api(`${API}/branch-rules`).then(r => { if (r.ok) { setD(r); setRows(r.rows) } else setMsg(r.error) }) }, [])
  const set = (i, k, v) => setRows(rs => rs.map((r, j) => j === i ? { ...r, [k]: v } : r))
  const save = async () => {
    const r = await api(`${API}/branch-rules`, 'POST', { rows })
    if (r.ok) { setD(r); setRows(r.rows); setMsg('Saved'); onSaved && onSaved() } else setMsg(r.error)
    setTimeout(() => setMsg(''), 3000)
  }
  if (!d) return msg ? <div className="alert alert-error">{msg}</div> : <span className="spinner" />
  // only the rule(s) that apply to this work item: its JIRA prefix and issue type (the default rule of the prefix when the type has none)
  const pre = String(itemKey || '').split('-')[0].toLowerCase(), ty = String(issueType || '').toLowerCase()
  const lc = v => String(v || '').trim().toLowerCase()
  const forPrefix = rows.map((r, i) => i).filter(i => !pre || !lc(rows[i]['JIRA Prefix']) || lc(rows[i]['JIRA Prefix']) === pre)
  const byType = forPrefix.filter(i => ty && lc(rows[i]['Ticket Type']) === ty)
  const relevant = new Set(byType.length ? byType : forPrefix.filter(i => lc(rows[i]['Default']) === 'yes'))
  const filtered = !!itemKey && !all && relevant.size > 0
  const shown = rows.map((r, i) => i).filter(i => !filtered || relevant.has(i))
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 10, marginTop: 8 }}>
      <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Repo branch rules <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>— branch = Prefix + JIRA ID + Midfix + story title (snake_case) + Postfix</span></div>
      <div style={{ overflowX: 'auto' }}>
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead><tr>{[...d.cols, ''].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{shown.map(i => { const r = rows[i]; return (
            <tr key={i}>{d.cols.map(c => <td key={c} style={{ ...td, padding: '4px 4px' }}>
              {c === 'Default' ? <select value={r[c]} onChange={e => set(i, c, e.target.value)} style={field}><option value=""></option><option>Yes</option></select>
                : <input value={r[c] || ''} onChange={e => set(i, c, e.target.value)} style={{ ...field, width: c === 'Application' || c === 'Ticket Type' ? 110 : 90 }} />}</td>)}
              <td style={{ ...td, padding: '4px 4px' }}><button className="btn btn-sm btn-danger" style={small} onClick={() => setRows(rs => rs.filter((_, j) => j !== i))}>✕</button></td></tr>) })}</tbody>
        </table>
      </div>
      <div style={{ display: 'flex', gap: 8, marginTop: 8, alignItems: 'center' }}>
        <button className="btn btn-sm" onClick={() => setRows(rs => [...rs, { ...Object.fromEntries(d.cols.map(c => [c, ''])), ...(itemKey && !all ? { 'JIRA Prefix': String(itemKey).split('-')[0], 'Ticket Type': issueType || '' } : {}) }])}>＋ Add rule</button>
        {itemKey && relevant.size > 0 && <button className="btn btn-sm" onClick={() => setAll(a => !a)}>{all ? 'Show only this ticket rule' : `Show all ${rows.length} rules`}</button>}
        <button className="btn btn-sm btn-primary" onClick={save}>Save rules</button>
        {msg && <span style={{ fontSize: 12, color: msg === 'Saved' ? '#2e7d32' : '#c62828' }}>{msg}</span>}
        <span style={{ fontSize: 11, color: 'var(--text-muted)', marginLeft: 'auto' }}>{d.file}</span>
      </div>
    </div>
  )
}

// Development stage: repo branch rule, the project's branches (checkout / delete) and creating a new branch
function BranchPanel({ d, itemKey, reload }) {
  const proj = d.project
  const [pv, setPv] = useState(null)
  const [newBranch, setNewBranch] = useState('')
  const [busy, setBusy] = useState('')
  const [steps, setSteps] = useState(null)         // result of a checkout / branch setup
  const [stale, setStale] = useState(null)         // { branch, files } waiting for "revert & proceed"
  const [err, setErr] = useState('')
  const [rules, setRules] = useState(false)
  const [relBr, setRelBr] = useState('')            // the application's release branch for the ticket's fix version
  const [from, setFrom] = useState('default')       // 'default' = master/main, 'release' = the release branch
  const [publish, setPublish] = useState(true)      // after creating from the release branch: remote branch, empty commit, push, PR, GP run
  const [gps, setGps] = useState({})              // feature branch -> its first (baseline) GP run
  const [retrig, setRetrig] = useState({})          // branch -> project id that the retriggered run must exceed
  const [gpWatch, setGpWatch] = useState(false)
  const [pendingBase, setPendingBase] = useState({})  // branch -> baseline GP waiting for the IT push    // poll for the GP job link after a publish
  const retrigRef = useRef({})
  retrigRef.current = retrig
  const loadGps = useCallback(() => {
    const a = (((pv?.ok && pv.rule?.application) || proj?.application) || '').trim(); if (!a) return
    fetch(`/api/tools/gp-run/projects?app=${encodeURIComponent(a)}`).then(r => r.json()).then(d => {
      const m = {}
      ;(d.rows || []).forEach(r => { const b = (r.feature_branch || '').trim(); if (b && (!m[b] || Number(r.project_id) > Number(m[b].project_id))) m[b] = r })
      Object.entries(retrigRef.current).forEach(([b, prev]) => { if (!m[b] || Number(m[b].project_id) <= prev) m[b] = { project_id: prev, status: 'starting', branch: b } })
      setGps(m)
      fetch(`/api/project-management/sprint/ei-baseline?app=${encodeURIComponent(a)}`).then(r => r.json()).then(x => { const p = {}; (x.items || []).forEach(i => { if (i.state === 'pending') p[i.branch] = i }); setPendingBase(p) }).catch(() => {})
      if ((proj?.branches || []).every(([, v]) => m[v]?.jenkins_url)) setGpWatch(false)
    }).catch(() => {})
  }, [pv?.rule?.application, proj?.application, proj?.branches?.length])   // eslint-disable-line
  useEffect(() => { loadGps() }, [loadGps])
  useEffect(() => { if (!gpWatch) return; const id = setInterval(loadGps, 15000); return () => clearInterval(id) }, [gpWatch, loadGps])
  const retriggerGp = async (branch, row) => {
    if (!window.confirm(`Retrigger the baseline GP for ${branch}? The new run replaces GP #${String(row.job_id || row.project_id).replace(/^#/, '')}.`)) return
    const a = ((pv?.ok && pv.rule?.application) || proj?.application || '').trim()
    const d = await fetch(`/api/tools/gp-run/new-run-defaults?env=local&app=${encodeURIComponent(a)}`).then(r => r.json()).then(x => x.values || {}).catch(() => ({}))
    const r = await api('/api/tools/gp-run/trigger', 'POST', { app: a, feature_branch: branch, dest_branch: row.dest_branch || relBr,
      auto_merge: d.auto_merge ? 'yes' : 'no', run_sonar: d.run_sonar === false ? 'no' : 'yes', run_integration_test: d.run_integration_test ? 'yes' : 'no',
      auto_retrigger: !!(d.auto_retrigger && d.run_sonar !== false), auto_retrigger_ut: !!d.auto_retrigger_ut, max_retriggers: d.max_retriggers || 3,
      integ_category: '', integ_custom: '', integ_groups: '' })
    if (!r.ok) { setErr(r.error || 'Could not retrigger GP'); return }
    setRetrig(x => ({ ...x, [branch]: Number(row.project_id) || 0 })); setGps(g => ({ ...g, [branch]: { project_id: row.project_id, status: 'starting' } })); setGpWatch(true)
  }
  const loadPv = useCallback(() => {
    if (!proj) return
    api(`${SPRINT_API}/project-preview`, 'POST', { jira_id: itemKey, story: proj.story, issue_type: proj.issue_type }).then(r => {
      setPv(r); if (r.ok) setNewBranch(r.next_branch_suggestion || r.branch_name || '')
    })
  }, [itemKey, proj?.story, proj?.issue_type])
  useEffect(() => { loadPv() }, [loadPv])
  useEffect(() => {
    const fv = pv?.ok && pv.fix_versions?.[0], a = ((pv?.ok && pv.rule?.application) || proj?.application || '').toLowerCase()
    if (!fv || !a) { setRelBr(''); return }
    api('/api/project-management/sprint/resolve-release-branch', 'POST', { app: a, fix_version: fv }).then(r => { setRelBr(r.ok && r.release_branch ? r.release_branch : '') })
  }, [pv?.fix_versions?.[0], pv?.rule?.application])   // eslint-disable-line
  if (!proj) return <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 10 }}>No project information for this work item yet.</div>
  const app = (pv?.ok && pv.rule?.application) || proj.application
  const setup = async (branch, confirm_revert = false, opts = null) => {
    setBusy('setup:' + branch); setErr(''); setSteps(null); setStale(null)
    const r = await api(`${SPRINT_API}/project-setup-branch`, 'POST', { application: app, branch_name: branch, confirm_revert, ...(opts || {}) })
    setBusy('')
    if (r.stale_files) { setStale({ branch, files: r.changed_files, opts }); setSteps(r.steps || []); return }
    setSteps(r.steps || []); if (!r.ok) setErr(r.error || 'Failed')
    return r
  }
  const create = async () => {
    const name = newBranch.trim()
    if (!name) return
    setBusy('create'); setErr('')
    const r = await api(`${SPRINT_API}/project-add-branch`, 'POST', { jira_id: itemKey, branch_name: name, team: proj.team })
    if (!r.ok) { setBusy(''); setErr(r.error); return }
    await reload()
    setBusy('')
    const rel = from === 'release' && relBr
    if (rel && publish) setGpWatch(true)
    await setup(name, false, rel ? { base_branch: relBr, publish, ticket: itemKey, pr_title: `${itemKey}: ${proj.story || name}` } : null)
  }
  const del = async (label, name) => {
    if (!window.confirm(`Delete local branch ${name}?`)) return
    setBusy('del:' + name)
    const r = await api(`${SPRINT_API}/project-delete-branch`, 'POST', { jira_id: itemKey, branch_name: name, branch_label: label, application: app, team: proj.team })
    setBusy(''); if (!r.ok) setErr(r.error); else reload()
  }
  const ap = APP_SLUG[(app || '').toUpperCase()]
  const rule = pv?.ok ? pv.rule : null
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #6a1b9a', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6 }}>🌿 Repository &amp; branches <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--text-muted)' }}>— where the development of this work item happens</span></div>
      <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', alignItems: 'center', fontSize: 12, marginBottom: 8 }}>
        <span>Application {ap ? <button className="btn btn-sm" style={{ ...small, color: '#1565c0' }} onClick={() => nav2(`/local-app/${ap}`)}>{app} ↗</button> : <b>{app || '—'}</b>}</span>
        {rule && <span style={{ color: 'var(--text-muted)' }}>Rule: <code>{rule.branch_prefix}{itemKey}{rule.branch_midfix}…{rule.branch_postfix}</code> {pv.is_default && <i>(default rule - issue type not matched)</i>}</span>}
        {pv && !pv.ok && <span style={{ color: '#c62828' }}>{pv.error}</span>}
        <button className="btn btn-sm" style={{ ...small, marginLeft: 'auto' }} onClick={() => setRules(r => !r)}>{rules ? 'Hide' : '⚙ Edit'} branch rules</button>
      </div>
      {rules && <RulesEditor onSaved={loadPv} itemKey={itemKey} issueType={proj.issue_type} />}

      <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)', textTransform: 'uppercase', margin: '10px 0 4px' }}>Existing branches</div>
      {proj.branches.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No branch yet.</div> : proj.branches.map(([k, v]) => (
        <div key={k} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, padding: '2px 0', flexWrap: 'wrap' }}>
          <span style={{ width: 64, color: 'var(--text-muted)' }}>{k}</span>
          <button onClick={() => setup(v)} disabled={!!busy} title="Check this branch out in the local application" style={{ background: 'none', border: 'none', color: 'var(--primary)', textDecoration: 'underline dotted', cursor: 'pointer', fontFamily: 'monospace', fontSize: 12, padding: 0 }}>{v}</button>
          {gps[v] && (gps[v].jenkins_url
            ? <a href={gps[v].jenkins_url} target="_blank" rel="noreferrer" title={`Baseline GP job - ${gps[v].status || ''}`} style={{ fontSize: 11, padding: '1px 8px', borderRadius: 8, border: '1px solid var(--border)', textDecoration: 'none', whiteSpace: 'nowrap' }}>Baseline GP #{String(gps[v].job_id || '').replace(/^#/, '') || gps[v].project_id} · {gps[v].status || 'running'}</a>
            : <span style={{ fontSize: 11, color: 'var(--text-muted)' }} title="Waiting for the Jenkins job to start">Baseline GP {gps[v].status || 'starting'}…</span>)}
          {!gps[v] && pendingBase[v] && <span style={{ fontSize: 11, color: 'var(--text-muted)' }} title={`When the IT is committed and pushed, a pull request to ${pendingBase[v].base} is opened and the baseline GP is triggered`}>Baseline GP: after the IT is pushed</span>}
          {gps[v] && gps[v].status !== 'starting' && <button onClick={() => retriggerGp(v, gps[v])} disabled={!!busy} title="Retrigger the baseline GP - the new run replaces this GP job" style={{ background: 'none', border: '1px solid var(--border)', borderRadius: 8, cursor: 'pointer', fontSize: 11, padding: '0 6px' }}>↻ Retrigger GP</button>}
          <button onClick={() => del(k, v)} disabled={!!busy} title="Delete the local branch" style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#999' }}>🗑</button>
        </div>))}

      <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)', textTransform: 'uppercase', margin: '10px 0 4px' }}>New branch</div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <input value={newBranch} onChange={e => setNewBranch(e.target.value)} style={{ ...field, flex: '1 1 380px', maxWidth: 620, fontFamily: 'monospace' }} placeholder={pv?.ok ? '' : 'branch name'} />
        <button className="btn btn-sm btn-primary" disabled={!!busy || !newBranch.trim()} onClick={create}>{busy === 'create' ? 'Creating…' : 'Create branch & check out'}</button>
      </div>
      {relBr && (
        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, marginTop: 6 }}>
          <label>Create from <select value={from} onChange={e => setFrom(e.target.value)} style={field}><option value="release">{relBr} (release branch)</option><option value="default">master / main</option></select></label>
          {from === 'release' && <label style={{ display: 'flex', gap: 6, alignItems: 'center', cursor: 'pointer' }} title="Nothing is pushed now. When the IT is generated, run locally, committed and pushed (Git Push), the pull request to the release branch is opened and the baseline GP is triggered">
            <input type="checkbox" checked={publish} onChange={e => setPublish(e.target.checked)} /> Baseline GP after the IT is pushed (PR to {relBr} + GP)</label>}
        </div>)}
      {busy.startsWith('setup') && <div style={{ fontSize: 12, marginTop: 8 }}><span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> Setting up the branch…</div>}
      {err && <div className="alert alert-error" style={{ marginTop: 8, fontSize: 12 }}>{err}</div>}
      {stale && (
        <div style={{ marginTop: 8, fontSize: 12, border: '1px solid #ffcc80', background: 'rgba(230,81,0,0.07)', borderRadius: 6, padding: 8 }}>
          <b style={{ color: '#e65100' }}>⚠ Uncommitted changes in the repository:</b>
          <div style={{ fontFamily: 'monospace', fontSize: 11, maxHeight: 100, overflow: 'auto', margin: '4px 0' }}>{stale.files.map((f, i) => <div key={i}>{f}</div>)}</div>
          <button className="btn btn-sm btn-primary" onClick={() => setup(stale.branch, true, stale.opts)}>Revert &amp; proceed</button>{' '}<button className="btn btn-sm" onClick={() => setStale(null)}>Abort</button>
        </div>)}
      {steps && steps.length > 0 && !stale && (
        <div style={{ marginTop: 8 }}>{steps.map((st, i) => (
          <div key={i} style={{ fontSize: 12, display: 'flex', gap: 6 }}>
            <span style={{ color: st.status === 'ok' ? '#2e7d32' : st.status === 'warning' ? '#e65100' : '#c62828' }}>{st.status === 'ok' ? '✓' : st.status === 'warning' ? '⚠' : '✗'}</span>
            <b>{st.label}</b><span style={{ color: 'var(--text-muted)' }}>{st.detail ? `— ${st.detail}` : ''}</span></div>))}</div>)}
    </div>
  )
}

// Implement Clone stage: a ticket that already has a Clone Workflow project is associated with it (its status feeds the stage);
// only a ticket without one starts a new clone workflow, with the ticket and release version filled in
// Release branch / App version / Code freeze / Release date of the ticket - the same block Sprint > My Stories > Project shows
function ReleaseInfo({ itemKey, proj }) {
  const [pv, setPv] = useState(null)
  useEffect(() => { api(`${SPRINT_API}/project-preview`, 'POST', { jira_id: itemKey, story: proj.story, issue_type: proj.issue_type }).then(setPv) }, [itemKey])
  if (!pv?.ok || !pv.fix_versions?.length) return null
  return <div style={{ marginTop: 8 }}><FixVersionBlock fixVersions={pv.fix_versions} app={(pv.rule?.application || proj.application || '').toLowerCase()} codeFreezeDate={pv.code_freeze_date} releaseDate={pv.release_date} /></div>
}

// Release Stabilization and Mechanics: associate the Bug - Clone / Feature - Clone tickets this work covers
function AssocPanel({ itemKey, typ }) {
  const [data, setData] = useState(null)
  const [k, setK] = useState('')
  const [t, setT] = useState('Bug - Clone')
  const [err, setErr] = useState('')
  const url = `${API}/item/${encodeURIComponent(typ)}/${itemKey}/associations`
  const load = () => api(url).then(r => setData(r.ok ? r : { associations: [], types: ['Bug - Clone', 'Feature - Clone'] }))
  useEffect(() => { load() }, [itemKey])
  const add = async () => { setErr(''); const r = await api(url, 'POST', { key: k, type: t }); if (!r.ok) setErr(r.error); else { setK(''); setData(r) } }
  const del = async key => setData(await api(url, 'DELETE', { key }))
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #6a1b9a', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6 }}>🔗 Associated clone tickets <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--text-muted)' }}>— Bug - Clone / Feature - Clone tickets covered by {itemKey}</span></div>
      {!data ? <span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> : <>
        {data.associations.length === 0 && <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 6 }}>No clone tickets associated yet.</div>}
        {data.associations.map(a => (
          <div key={a.key} style={{ display: 'flex', gap: 12, alignItems: 'center', fontSize: 12, padding: '4px 0', borderTop: '1px dashed var(--border)' }}>
            <b>{a.key}</b>
            <span style={{ background: 'var(--surface2)', border: '1px solid var(--border)', borderRadius: 10, padding: '1px 9px', fontSize: 11 }}>{a.type}</span>
            {a.ei_type ? <span style={{ color: 'var(--text-muted)' }}>{a.workflow}</span> : <span style={{ color: 'var(--text-muted)' }}>not yet in Engineering Intelligence</span>}
            <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
              {a.ei_type && <button className="btn btn-sm" style={small} onClick={() => nav2(`${BASE}/work-items/${a.ei_slug}/${a.key}`)}>Open ↗</button>}
              <button className="btn btn-sm" style={{ ...small, color: '#c62828' }} onClick={() => del(a.key)}>Remove</button>
            </span>
          </div>))}
        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          <input value={k} onChange={e => setK(e.target.value)} onKeyDown={e => e.key === 'Enter' && add()} placeholder="PAYOR-210071" style={{ ...field, width: 150, textTransform: 'uppercase' }} />
          <select value={t} onChange={e => setT(e.target.value)} style={field}>{data.types.map(x => <option key={x}>{x}</option>)}</select>
          <button className="btn btn-sm btn-primary" onClick={add} disabled={!k.trim()}>＋ Associate</button>
        </div>
        {err && <div style={{ fontSize: 12, color: '#c62828', marginTop: 6 }}>{err}</div>}
      </>}
    </div>
  )
}

// Folder-style picker of the test package (src/test/java/<package>) the generated IT is placed in
function PkgTree({ packages, value, onPick }) {
  const [open, setOpen] = useState({}), [nw, setNw] = useState('')
  const root = useMemo(() => {
    const r = { kids: {} }
    packages.forEach(p => { let n = r; p.split('.').forEach(seg => { n = n.kids[seg] = n.kids[seg] || { kids: {} } }) })
    return r
  }, [packages])
  const isOpen = path => open[path] ?? (value === path || value.startsWith(path + '.'))
  const Node = ({ name, node, path, depth }) => {
    const names = Object.keys(node.kids).sort(), has = names.length > 0, o = isOpen(path)
    return (
      <div>
        <div onClick={() => onPick(path)} style={{ display: 'flex', alignItems: 'center', gap: 4, padding: '2px 6px', paddingLeft: 6 + depth * 14, cursor: 'pointer', fontSize: 12,
          background: value === path ? 'rgba(25,118,210,0.18)' : 'transparent', fontWeight: value === path ? 700 : 400 }}>
          <span onClick={e => { e.stopPropagation(); setOpen(x => ({ ...x, [path]: !o })) }} style={{ width: 12, color: 'var(--text-muted)' }}>{has ? (o ? '▾' : '▸') : ''}</span>
          <span>{o && has ? '📂' : '📁'} {name}</span>
        </div>
        {o && names.map(n => <Node key={n} name={n} node={node.kids[n]} path={path ? path + '.' + n : n} depth={depth + 1} />)}
      </div>)
  }
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 6, flex: 1, minWidth: 260 }}>
      <div style={{ maxHeight: 220, overflow: 'auto', padding: '3px 0' }}>
        {Object.keys(root.kids).sort().map(n => <Node key={n} name={n} node={root.kids[n]} path={n} depth={0} />)}
        {packages.length === 0 && <div style={{ padding: 8, fontSize: 12, color: 'var(--text-muted)' }}>No folders found - choose a module.</div>}
      </div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', padding: 6, borderTop: '1px solid var(--border)', fontSize: 12 }}>
        <span style={{ color: 'var(--text-muted)' }}>Place in:</span><code style={{ flex: 1, wordBreak: 'break-all' }}>{value || 'select a folder'}</code>
        <input value={nw} onChange={e => setNw(e.target.value.replace(/[^A-Za-z0-9_]/g, ''))} placeholder="new subfolder" style={{ ...field, width: 110, padding: '2px 6px', fontSize: 12 }} />
        <button className="btn btn-sm" style={small} disabled={!nw || !value} onClick={() => { onPick(value + '.' + nw); setNw('') }}>＋ Folder</button>
      </div>
    </div>
  )
}

// IT(s) generated in Reproduction Analysis, with their methods: run the class or one method here, or open it in the application's IT tab and come back
function ItRunner({ itemKey, typ, stage, label, tick = 0 }) {
  const loc = useLocation()
  const itUrl = `${API}/item/${encodeURIComponent(typ)}/${itemKey}`
  const [its, setIts] = useState([])                           // ITs generated for this work item (with their @Test methods)
  const [runs, setRuns] = useState({})                         // 'fqcn#method' | 'fqcn' -> { job, status, out }
  const loadIts = () => api(`${itUrl}/its`).then(r => setIts(r.ok ? r.items : []))
  useEffect(() => { loadIts() }, [itemKey, tick])
  useEffect(() => {
    const live = Object.entries(runs).filter(([, v]) => v.status === 'running')
    if (!live.length) return
    const id = setInterval(async () => {
      for (const [k, v] of live) {
        const d = await api(`/api/project-management/sonar-report/ai-job/${v.job}`)
        if (d.ok) setRuns(r => ({ ...r, [k]: { ...r[k], status: d.status, out: (d.output || '').slice(-6000) } }))
      }
    }, 3000)
    return () => clearInterval(id)
  }, [runs])
  const runIt = async (e, method) => {
    const k = e.fqcn + (method ? '#' + method : '')
    setRuns(r => ({ ...r, [k]: { status: 'starting', out: '' } }))
    const d = await api(`/api/it/local/${e.app}/run`, 'POST', { module: e.module, cls: e.cls, method: method || '', auto_module: true })
    setRuns(r => ({ ...r, [k]: d.ok ? { job: d.job_id, status: 'running', out: '' } : { status: 'error', out: d.error || 'Could not start' } }))
  }
  const openInApp = e => nav2(`/local-app/${e.app}`, { state: { openTab: 'it', itClass: e.fqcn, from: 'ei', returnTo: loc.pathname, openStage: stage, backLabel: `${itemKey} · ${label}` } })
  const runBadge = k => { const v = runs[k]; if (!v) return null; const ok = v.status === 'done' && /BUILD SUCCESS/.test(v.out || ''); return <span style={{ fontSize: 11, color: v.status === 'running' || v.status === 'starting' ? '#ff9800' : ok ? '#2e7d32' : '#c62828' }}>{v.status === 'running' || v.status === 'starting' ? '⏳ running…' : ok ? '✔ passed' : '✖ ' + (v.status === 'done' ? 'failed' : v.status)}</span> }
  return (
    <>
      {its.length > 0 && (
        <div style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 8, margin: '8px 0' }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Generated integration tests (from Reproduction Analysis)</div>
          {its.map(e => (
            <div key={e.fqcn} style={{ marginBottom: 8 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12 }}>
                <b style={{ wordBreak: 'break-all' }}>{e.fqcn}</b><span style={{ color: 'var(--text-muted)' }}>module {e.module}</span>
                {!e.exists && <span style={{ color: '#c62828' }}>file not found</span>}
                <span style={{ flex: 1 }} />
                {runBadge(e.fqcn)}
                <button className="btn btn-sm" disabled={!e.exists || runs[e.fqcn]?.status === 'running'} onClick={() => runIt(e)} title="Run the whole class locally">▶ Run class</button>
                <button className="btn btn-sm" disabled={!e.exists} onClick={() => openInApp(e)} title="Open it in the application's IT tab; the Back button there returns to this stage">Open in App › IT ↗</button>
              </div>
              {e.methods.map(m => (
                <div key={m} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, padding: '2px 0 2px 18px' }}>
                  <code style={{ flex: 1, wordBreak: 'break-all' }}>{m}</code>{runBadge(e.fqcn + '#' + m)}
                  <button className="btn btn-sm" disabled={runs[e.fqcn + '#' + m]?.status === 'running'} onClick={() => runIt(e, m)} title="Run only this method locally">▶ Run method</button>
                </div>))}
              {e.exists && e.methods.length === 0 && <div style={{ fontSize: 12, color: 'var(--text-muted)', paddingLeft: 18 }}>No @Test method found in the class.</div>}
              {Object.entries(runs).filter(([k, v]) => (k === e.fqcn || k.startsWith(e.fqcn + '#')) && v.out).slice(-1).map(([k, v]) => (
                <pre key={k} style={{ margin: '4px 0 0 18px', maxHeight: 200, overflow: 'auto', fontSize: 11, background: 'var(--surface2)', padding: 6, borderRadius: 4, whiteSpace: 'pre-wrap' }}>{k + '\n' + v.out}</pre>))}
            </div>))}
        </div>)}
    </>
  )
}

// Steps to reproduce (bug_reproduction_steps.xlsx in the reproduction stage folder): populate from the JIRA description and / or edit by hand
function ReproSteps({ itemKey, typ }) {
  const loc = useLocation()
  const url = `${API}/item/${encodeURIComponent(typ)}/${itemKey}/repro-steps`
  const [steps, setSteps] = useState(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [itTick, setItTick] = useState(0)
  const [it, setIt] = useState(null)                               // Generate IT: { modules, packages, module, pkg, cls, busy, msg, ok, prompt }
  const itUrl = `${API}/item/${encodeURIComponent(typ)}/${itemKey}`
  const setItF = p => setIt(v => ({ ...v, ...p }))
  const openIt = async () => {
    setIt({ busy: true, modules: [], packages: [], module: '', pkg: '', cls: '' })
    const r = await api(`${itUrl}/it-targets`)
    setIt(r.ok ? { modules: r.modules, packages: [], module: r.modules[0] || '', pkg: '', cls: r.class_name, msg: r.modules.length ? '' : `No integration test modules are configured for ${r.application} (it_config.xlsx).` } : { modules: [], packages: [], msg: r.error })
    if (r.ok && r.modules[0]) pickMod(r.modules[0], r.class_name)
  }
  const pickMod = async (m, cls) => {
    setItF({ module: m, pkg: '', packages: [], busy: true, ...(cls ? { cls } : {}) })
    const r = await api(`${itUrl}/it-targets?module=${encodeURIComponent(m)}`)
    setItF({ busy: false, packages: r.ok ? r.packages : [], msg: r.ok ? '' : r.error })
  }
  const genIt = async () => {
    setItF({ busy: true, msg: 'AI is writing the integration test - this can take a few minutes…', ok: false, prompt: '' })
    const r = await api(`${itUrl}/generate-it`, 'POST', { module: it.module, package: it.auto ? '' : it.pkg, class_name: it.cls, auto: !!it.auto })
    setItF({ busy: false, ok: r.ok, msg: r.ok ? `Created ${r.fqcn} - ${r.file}` : r.error, prompt: r.prompt || '', fqcn: r.ok ? r.fqcn : '', app: r.ok ? r.application : '' })
    if (r.ok) setItTick(n => n + 1)
  }
  useEffect(() => { api(url).then(r => setSteps(r.ok ? r.steps : [])) }, [itemKey])
  const save = async next => { setSteps(next); const r = await api(url, 'PUT', { steps: next }); if (!r.ok) setMsg(r.error) }
  const fromJira = async () => {
    setBusy(true); setMsg('')
    const r = await api(url, 'POST', {})
    setBusy(false)
    if (r.ok) { setSteps(r.steps); setMsg(`Populated ${r.steps.length} step(s) from JIRA`) } else setMsg(r.error)
  }
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #00838f', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
        <b style={{ fontSize: 14 }}>🧪 Steps to reproduce</b>
        <button className="btn btn-sm" style={{ marginLeft: 'auto' }} disabled={busy} onClick={fromJira}>{busy ? 'Reading JIRA…' : '⬇ Populate from JIRA'}</button>
        <button className="btn btn-sm" onClick={() => save([...(steps || []), ''])}>＋ Add step</button>
        <button className="btn btn-sm" title="AI (Rovo Dev, or the configured agent when acli is not installed) writes an integration test from the JIRA ticket and the steps" onClick={() => it ? setIt(null) : openIt()}>🤖 Generate IT</button>
      </div>
      {it && (
        <div style={{ border: '1px dashed var(--border)', borderRadius: 6, padding: 8, marginBottom: 8 }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <select value={it.module} onChange={e => pickMod(e.target.value)} style={field} title="Integration test module"><option value="">Module…</option>{it.modules.map(m => <option key={m}>{m}</option>)}</select>
            <div style={{ flex: 1, minWidth: 260 }}>
              <label style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }} title="The AI agent studies the module and places the IT in the package that fits best">
                <input type="checkbox" checked={!!it.auto} onChange={e => setItF({ auto: e.target.checked })} /> 🤖 Auto-detect package (the agent chooses the best place)
              </label>
              {it.auto ? <div style={{ fontSize: 12, color: 'var(--text-muted)', border: '1px dashed var(--border)', borderRadius: 6, padding: 10 }}>The package is chosen by the agent from the existing tests of <b>{it.module || 'the module'}</b>; the result shows where it was placed.</div>
                : <PkgTree packages={it.packages} value={it.pkg} onPick={p => setItF({ pkg: p })} />}
            </div>
            <input value={it.cls} onChange={e => setItF({ cls: e.target.value })} placeholder="Class name" style={{ ...field, width: 170 }} />
            <button className="btn btn-sm btn-primary" disabled={it.busy || !it.module || (!it.auto && !it.pkg.trim()) || !it.cls.trim()} onClick={genIt}>{it.busy ? 'Working…' : 'Generate with AI'}</button>
          </div>
          {it.msg && <div style={{ fontSize: 12, marginTop: 6, color: it.ok ? '#2e7d32' : 'var(--text-muted)' }}>{it.msg}</div>}
          {it.ok && it.fqcn && it.app && <button className="btn btn-sm btn-primary" style={{ marginTop: 6 }}
            onClick={() => nav2(`/local-app/${it.app}`, { state: { openTab: 'it', itClass: it.fqcn, from: 'ei', returnTo: loc.pathname, openStage: 'reproduction', backLabel: `${itemKey} · Reproduction Analysis` } })}>▶ Execute in App › IT</button>}
          {it.prompt && <textarea readOnly value={it.prompt} rows={5} style={{ ...field, width: '100%', marginTop: 6 }} title="Prompt - paste it into your AI tool manually" />}
        </div>)}
      <ItRunner itemKey={itemKey} typ={typ} stage="reproduction" label="Reproduction Analysis" tick={itTick} />
      {steps === null ? <span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> : steps.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No steps yet - populate from JIRA or add them manually.</div> :
        steps.map((t, i) => (
          <div key={i} style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 4 }}>
            <span style={{ width: 22, fontSize: 12, color: 'var(--text-muted)' }}>{i + 1}.</span>
            <input value={t} onChange={e => setSteps(steps.map((x, j) => j === i ? e.target.value : x))} onBlur={() => save(steps.filter(x => x.trim()))} style={{ ...field, flex: 1 }} />
            <button className="btn btn-sm" style={{ ...small, color: '#c62828' }} onClick={() => save(steps.filter((_, j) => j !== i))}>Delete</button>
          </div>))}
      {msg && <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>{msg}</div>}
    </div>
  )
}

// P6Spy (SQL log) and AppMap (recording) switches of the work item's application
function ObsToggles({ itemKey, typ }) {
  const [app, setApp] = useState('')
  const [st, setSt] = useState({ p6: null, am: null })
  const [msg, setMsg] = useState('')
  const load = a => Promise.all([api(`/api/local-app/${a}/p6spy/settings`), api(`/api/local-app/${a}/appmap/settings`)]).then(([p, m]) => setSt({ p6: p.ok ? !!p.enabled : null, am: m.ok ? !!m.enabled : null }))
  useEffect(() => { api(`${API}/item/${encodeURIComponent(typ)}/${itemKey}/rca`).then(r => { const a = (r.application || '').toLowerCase(); setApp(a); if (a) load(a) }) }, [itemKey])
  const toggle = async (which, on) => {
    setMsg(`${which === 'p6' ? 'P6Spy' : 'AppMap'}: applying…`)
    const r = await api(`/api/local-app/${app}/${which === 'p6' ? 'p6spy' : 'appmap'}/settings`, 'POST', { enabled: on })
    setMsg(r.ok ? (r.message || (which === 'am' && r.server_restart_needed ? 'AppMap is detached when the server restarts' : (which === 'p6' ? 'P6Spy' : 'AppMap') + (on ? ' turned on' : ' turned off'))) : r.error)
    load(app)
  }
  if (!app) return null
  return (
    <div style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, margin: '8px 0' }}>
      <b>Observability ({app}):</b>
      <label style={{ cursor: 'pointer' }}><input type="checkbox" disabled={st.p6 === null} checked={!!st.p6} onChange={e => toggle('p6', e.target.checked)} /> P6Spy (SQL log)</label>
      <label style={{ cursor: 'pointer' }}><input type="checkbox" disabled={st.am === null} checked={!!st.am} onChange={e => toggle('am', e.target.checked)} /> AppMap (recording)</label>
      {msg && <span style={{ color: 'var(--text-muted)' }}>{msg}</span>}
    </div>
  )
}

// Review PR: PR review comments, AI fix, re-run the generated IT, commit / push, execute GP
function ReviewPanel({ itemKey, typ }) {
  const loc = useLocation()
  const url = `${API}/item/${encodeURIComponent(typ)}/${itemKey}`
  const [d, setD] = useState(null), [busy, setBusy] = useState(false), [job, setJob] = useState(null), [msg, setMsg] = useState('')
  const [onlyOpen, setOnlyOpen] = useState(true)
  const load = () => { setBusy(true); api(`${url}/review`).then(r => { setD(r); setBusy(false) }) }
  useEffect(() => { load() }, [itemKey])
  useEffect(() => {
    if (!job || job.status !== 'running') return
    const id = setInterval(async () => { const r = await api(`/api/project-management/sonar-report/ai-job/${job.id}`); if (r.ok) setJob(j => ({ ...j, status: r.status, output: (r.output || '').slice(-8000) })) }, 3000)
    return () => clearInterval(id)
  }, [job?.id, job?.status])
  const comments = d?.comments || []
  const shown = comments.filter(c => !onlyOpen || !c.resolved)
  const fix = async () => {
    setMsg('')
    const r = await api(`${url}/review/fix`, 'POST', { comments: shown })
    if (!r.ok) { setMsg(r.error || 'Could not start'); return }
    setJob({ id: r.job_id, status: 'running', output: '' })
  }
  const push = async () => {
    const r = await api(`/api/project-management/sonar-report/ai-push/${job.id}`, 'POST', { what: 'Review comments fixed' })
    setJob(j => ({ ...j, pushed: !!r.ok })); setMsg(r.ok ? `Pushed: ${r.message} (${r.branch})` : `Push failed: ${r.error || ''} ${r.output || ''}`)
  }
  const gp = async () => { const r = await api(`${url}/review/gp`, 'POST', {}); setMsg(r.ok ? `GP triggered (run ${r.run_id}) for ${d.branch} → ${d.pr.base}` : `GP failed: ${r.error}`) }
  const box = { border: '1px solid var(--border)', borderLeft: '4px solid #6a1b9a', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }
  return (
    <div style={box}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
        <b style={{ fontSize: 14 }}>🔎 Review PR</b>
        {d?.pr && <a href={d.pr.html_url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>PR #{d.pr.number} ↗</a>}
        {d?.branch && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>branch <code>{d.branch}</code>{d.pr ? ` → ${d.pr.base}` : ''}</span>}
        <span style={{ flex: 1 }} />
        <button className="btn btn-sm" onClick={load} disabled={busy}>{busy ? 'Loading…' : '↻ Reload'}</button>
        {d?.pr && <button className="btn btn-sm" title="Open the comments in AI PR Review; Back returns here"
          onClick={() => nav2(`/developer-tools/copilot-review?prUrl=${encodeURIComponent(d.pr.html_url)}&back=${encodeURIComponent(loc.pathname)}&backStage=review_pr&backLabel=${encodeURIComponent(itemKey + ' · Review PR')}`)}>Open in AI PR Review ↗</button>}
      </div>
      {d && !d.ok && <div className="alert alert-error" style={{ fontSize: 12 }}>{d.error}</div>}
      {d?.ok && !d.pr && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No open pull request for branch <code>{d.branch}</code> yet - push the fix and create the PR first (Branch Management › Git Push / Pull Requests).</div>}
      {d?.comments_error && <div style={{ fontSize: 12, color: '#c62828' }}>Review comments: {d.comments_error}</div>}
      {d?.pr && (
        <>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', fontSize: 12, margin: '4px 0' }}>
            <span>{comments.length} comment{comments.length === 1 ? '' : 's'} · {comments.filter(c => !c.resolved).length} open</span>
            <label style={{ cursor: 'pointer' }}><input type="checkbox" checked={onlyOpen} onChange={e => setOnlyOpen(e.target.checked)} /> only unresolved</label>
          </div>
          <div style={{ maxHeight: 280, overflow: 'auto' }}>
            {shown.map((c, i) => (
              <div key={i} style={{ borderTop: '1px solid var(--border)', padding: '6px 4px', fontSize: 12, borderLeft: `3px solid ${c.resolved ? '#2e7d32' : '#e65100'}`, paddingLeft: 8 }}>
                <div style={{ color: 'var(--text-muted)' }}><code>{c.path}</code>{c.line ? `:${c.line}` : ''} {c.author && `· ${c.author.replace(/\[bot\]$/, '')}`} {c.resolved && '· ✓ resolved'} {c.url && <a href={c.url} target="_blank" rel="noreferrer">GitHub ↗</a>}</div>
                <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{c.body.slice(0, 900)}</div>
              </div>))}
            {shown.length === 0 && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No review comments to show.</div>}
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 8 }}>
            <button className="btn btn-sm btn-primary" disabled={!shown.length || job?.status === 'running'} onClick={fix}>{job?.status === 'running' ? 'AI is fixing…' : `🤖 Fix ${shown.length} comment${shown.length === 1 ? '' : 's'} with AI`}</button>
            {job?.status === 'running' && <button className="btn btn-sm" onClick={() => api(`/api/project-management/sonar-report/ai-abort/${job.id}`, 'POST', {})}>■ Abort</button>}
            <button className="btn btn-sm" disabled={job?.status !== 'done' || job?.pushed} onClick={push} title="git add, commit '<ticket>: Review comments fixed' and push to the origin branch">⬆ Commit &amp; push</button>
            <button className="btn btn-sm" onClick={gp} title="Trigger GP for the branch → PR base, with the Local New GP Run defaults">▶ Execute GP</button>
            {job && <span style={{ fontSize: 12, color: job.status === 'done' ? '#2e7d32' : job.status === 'running' ? '#ff9800' : '#c62828' }}>AI fix: {job.status}</span>}
          </div>
          {msg && <div style={{ fontSize: 12, marginTop: 6 }}>{msg}</div>}
          {job?.output && <pre style={{ margin: '6px 0 0', maxHeight: 200, overflow: 'auto', fontSize: 11, background: 'var(--surface2)', padding: 6, borderRadius: 4, whiteSpace: 'pre-wrap' }}>{job.output}</pre>}
        </>
      )}
      <div style={{ fontSize: 12, fontWeight: 600, marginTop: 10 }}>Re-run the IT after the fix</div>
      <ItRunner itemKey={itemKey} typ={typ} stage="review_pr" label="Review PR" />
    </div>
  )
}

// Root Cause Analysis with Claude: JIRA details + application information + prompt go to Claude (read-only). Defaults come from the stage rules
// of the workflow (RCA Agent Command / RCA Prompt / RCA Application Info) and can be overridden for this work item.
function RcaPanel({ itemKey, typ }) {
  const url = `${API}/item/${encodeURIComponent(typ)}/${itemKey}/rca`
  const [c, setC] = useState(null), [dr, setDr] = useState({ command: '', prompt: '', app_info: '' })
  const [job, setJob] = useState(null), [out, setOut] = useState(''), [msg, setMsg] = useState(''), [open, setOpen] = useState(false)
  const timer = useRef(null)
  const poll = id => {
    clearInterval(timer.current)
    const tick = async () => {
      const r = await api(`/api/project-management/sonar-report/ai-job/${id}`)
      if (!r.ok) return
      setJob({ id, status: r.status }); setOut(r.output || '')
      if (r.status !== 'running') clearInterval(timer.current)
    }
    tick(); timer.current = setInterval(tick, 3000)
  }
  useEffect(() => {
    api(url).then(r => { if (r.ok) { setC(r); setDr(r.settings); if (r.job) poll(r.job.id) } })
    return () => clearInterval(timer.current)
  }, [itemKey])
  const run = async () => {
    setMsg(''); setOut('')
    const r = await api(`${url}/run`, 'POST', dr)
    if (r.ok) poll(r.job_id); else setMsg(r.error)
  }
  const saveOv = async reset => {
    const r = await api(url, 'PUT', reset ? c.defaults : dr)
    if (r.ok) { setC(r); setDr(r.settings); setMsg(reset ? 'Back to the stage defaults' : 'Saved for this work item') } else setMsg(r.error)
  }
  const running = job?.status === 'running'
  const ta = { ...field, width: '100%', fontFamily: 'inherit' }
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #6a1b9a', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <b style={{ fontSize: 14 }}>🧠 RCA with Claude</b>
        {c && c.override.length > 0 && <span style={{ fontSize: 11, color: '#6a1b9a' }}>overridden for this work item: {c.override.join(', ')}</span>}
        <button className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={() => setOpen(o => !o)}>{open ? 'Hide' : 'Prompt & settings'}</button>
        <button className="btn btn-sm btn-primary" disabled={!c || running} onClick={run}>{running ? 'Claude is analysing…' : '▶ Run RCA'}</button>
      </div>
      {open && c && <div style={{ marginTop: 8 }}>
        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>Prompt</div>
        <textarea value={dr.prompt} onChange={e => setDr({ ...dr, prompt: e.target.value })} rows={5} style={ta} />
        <div style={{ fontSize: 12, fontWeight: 600, margin: '8px 0 3px' }}>Application information <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>- where Claude should look (modules, packages, logs, docs…). Application: {c.application || 'not set'}</span></div>
        <textarea value={dr.app_info} onChange={e => setDr({ ...dr, app_info: e.target.value })} rows={3} style={ta} placeholder="e.g. Look in claims-engine/ and the HRP pricing package; logs are under …" />
        <div style={{ fontSize: 12, fontWeight: 600, margin: '8px 0 3px' }}>Agent command <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>- blank = the Claude command of AI_Agent.xlsx</span></div>
        <input value={dr.command} onChange={e => setDr({ ...dr, command: e.target.value })} style={{ ...field, width: '100%' }} placeholder="claude" />
        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          <button className="btn btn-sm" onClick={() => saveOv(false)}>Save for this work item</button>
          <button className="btn btn-sm" onClick={() => saveOv(true)} disabled={!c.override.length}>Reset to stage defaults</button>
          <span style={{ fontSize: 11, color: 'var(--text-muted)', alignSelf: 'center' }}>Stage defaults are the rules of this stage in the workflow designer.</span>
        </div>
      </div>}
      {msg && <div style={{ fontSize: 12, color: '#c62828', marginTop: 6 }}>{msg}</div>}
      {job && <div style={{ fontSize: 12, marginTop: 6, color: job.status === 'done' ? '#2e7d32' : job.status === 'running' ? '#1565c0' : '#c62828', fontWeight: 600 }}>{job.status === 'running' ? 'Running…' : job.status === 'done' ? '✓ Finished' : 'Status: ' + job.status}</div>}
      {out && <pre style={{ margin: '6px 0 0', maxHeight: 420, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 12, background: 'var(--surface2)', padding: 8, borderRadius: 4 }}>{out}</pre>}
    </div>
  )
}

// Fix Implementation with Claude + the DWB build / deploy / validate loop:
// Implement Fix (Claude edits the repo) -> edited files / impacted modules -> Build & Deploy (bpm + dpm + wait for server start) -> Validate (lprt of the failing test).
// AutoFix repeats the loop until the test passes, the iteration limit is reached or Abort is clicked. Defaults come from the stage rules (Fix Agent Command / Fix Prompt / Restricted Paths / Max AutoFix Iterations).
function FixPanel({ itemKey, typ }) {
  const url = `${API}/item/${encodeURIComponent(typ)}/${itemKey}/fix`
  const [d, setD] = useState(null), [s, setS] = useState(null), [msg, setMsg] = useState(''), [open, setOpen] = useState(false)
  const timer = useRef(null)
  const load = useCallback(async keepForm => {
    const r = await api(url)
    if (!r.ok) return
    setD(r); if (!keepForm) setS(r.settings)
  }, [url])
  const inflight = useRef(false)
  const busyRef = useRef(false), lastBusy = useRef(false)
  // instant first paint without git (it takes ~15 s on a big repo), then the full state; polling only while something runs
  useEffect(() => {
    let dead = false
    api(url + '?quick=1').then(r => { if (!dead && r.ok) { setD(r); setS(r.settings) } })
    load(false)
    timer.current = setInterval(async () => {
      if (!busyRef.current) { if (lastBusy.current) { lastBusy.current = false; setTimeout(() => load(true), 11000) } return }   // one more refresh once the work has finished (the git result is cached for 10 s)
      lastBusy.current = true
      if (inflight.current) return
      inflight.current = true; await load(true); inflight.current = false
    }, 4000)
    return () => { dead = true; clearInterval(timer.current) }
  }, [itemKey])
  const act = async (a, body) => { setMsg(''); const r = await api(`${url}/${a}`, 'POST', body || {}); if (!r.ok) setMsg(r.error); load(true) }
  const save = async () => { const r = await api(url, 'PUT', s); if (r.ok) { setD(r); setS(r.settings); setMsg('Saved for this work item') } else setMsg(r.error) }
  if (!d || !s) return <div style={{ margin: '12px 0' }}><span className="spinner" style={{ width: 14, height: 14 }} /></div>
  const run = j => j?.status === 'running'
  const af = d.autofix
  const busy = run(d.agent) || run(d.build) || run(d.validate) || af?.running
  busyRef.current = !!busy
  const pass = d.validate?.status === 'done' && /BUILD SUCCESS/.test(d.validate.output || '') && /Tests run: [1-9]\d*, Failures: 0, Errors: 0/.test(d.validate.output || '')
  const col = j => !j ? 'var(--text-muted)' : j.status === 'running' ? '#1565c0' : j.status === 'done' ? '#2e7d32' : '#c62828'
  const ta = { ...field, width: '100%', fontFamily: 'inherit' }
  const Block = ({ title, j, extra }) => j && (
    <div style={{ marginTop: 8 }}>
      <div style={{ fontSize: 12, fontWeight: 600, color: col(j) }}>{title}: {j.status === 'running' ? 'running…' : j.status === 'done' ? '✓ finished' : j.status} {extra}</div>
      {j.output && <pre style={{ margin: '3px 0 0', maxHeight: 260, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 11, background: 'var(--surface2)', padding: 8, borderRadius: 4 }}>{j.output}</pre>}
    </div>)
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #00838f', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <b style={{ fontSize: 14 }}>🛠 Fix with AI</b>
        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{d.application} · branch <code>{d.branch || '?'}</code></span>
        <button className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={() => setOpen(o => !o)}>{open ? 'Hide' : 'Settings'}</button>
      </div>

      <div style={{ display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0', flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12 }}>Failing test:</span>
        <input value={s.test} onChange={e => setS({ ...s, test: e.target.value })} onBlur={save} placeholder="Class#method, Class.method, pkg.Class#m1+m2 … (several allowed)" title="Any format: Class#method, Class.method, pkg.Class#m1+m2, Class::method, several separated by space / comma / line" style={{ ...field, width: 460 }} />
        <span style={{ fontSize: 12 }}>module</span>
        <input value={s.test_module} onChange={e => setS({ ...s, test_module: e.target.value })} onBlur={save} placeholder="e.g. claims-st" style={{ ...field, width: 120 }} />
      </div>

      {d.tests?.length > 0 && <div style={{ fontSize: 11, color: 'var(--text-muted)', margin: '-4px 0 8px' }}>Runs: {d.tests.map(x => <code key={x.spec} style={{ marginRight: 8 }}>{x.spec}</code>)}{s.test_module ? '' : ' (module not found - enter it)'}</div>}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => act('implement', s)}>{run(d.agent) ? 'Claude is fixing…' : '🧠 Implement Fix'}</button>
        <button className="btn btn-sm" disabled={busy || !d.modules.length} onClick={() => act('build', { with_deps: s.with_deps })}>{run(d.build) ? 'Building / deploying…' : '🔨 Build & Deploy'}</button>
        <label style={{ fontSize: 12 }} title="Builds the dependent modules too (build_module.js -dist) and shows them below"><input type="checkbox" checked={s.with_deps} onChange={e => { const v = { ...s, with_deps: e.target.checked }; setS(v); api(url, 'PUT', v) }} /> with dependencies</label>
        <button className="btn btn-sm" disabled={busy || !s.test} onClick={() => act('validate', s)}>{run(d.validate) ? 'Running test…' : '✔ Validate'}</button>
        <span style={{ borderLeft: '1px solid var(--border)', height: 20, margin: '0 4px' }} />
        <button className="btn btn-sm" style={{ background: '#00838f', color: '#fff' }} disabled={busy || !s.test} onClick={() => act('autofix', s)}>⚙ AutoFix</button>
        <button className="btn btn-sm" style={{ color: '#c62828' }} disabled={!busy} onClick={() => act('abort')}>■ Abort</button>
        {d.validate && !busy && <b style={{ fontSize: 12, color: pass ? '#2e7d32' : '#c62828' }}>{pass ? '✓ test passes' : '✗ test not passing'}</b>}
      </div>
      {msg && <div style={{ fontSize: 12, color: '#c62828', marginTop: 6 }}>{msg}</div>}

      {af && <div style={{ fontSize: 12, marginTop: 8, padding: '6px 10px', background: 'var(--surface2)', borderRadius: 4 }}>
        <b>AutoFix</b> {af.running ? <span style={{ color: '#1565c0' }}>iteration {af.iteration}/{af.max} · {af.phase}</span> : <span style={{ color: /^fixed/.test(af.result) ? '#2e7d32' : '#c62828' }}>{af.result || 'finished'}</span>}
        {af.log?.length > 0 && <div style={{ fontFamily: 'monospace', fontSize: 11, marginTop: 4, color: 'var(--text-muted)' }}>{af.log.slice(-6).map((l, i) => <div key={i}>{l}</div>)}</div>}
      </div>}

      <div style={{ marginTop: 10 }}>
        <div style={{ fontSize: 12, fontWeight: 600 }}>Edited files ({d.files.length}) <button className="btn btn-sm" style={{ ...small, marginLeft: 6 }} onClick={() => load(true)}>↻</button></div>
        {d.files.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No change in the working tree yet. Click Implement Fix.</div> :
          <table style={{ fontSize: 12, borderCollapse: 'collapse', marginTop: 3, width: '100%' }}><tbody>
            {d.files.map(f => (
              <tr key={f.file} style={{ borderTop: '1px solid var(--border)' }}>
                <td style={{ width: 28, color: '#6a1b9a', fontWeight: 600 }}>{f.state}</td>
                <td style={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>{f.file}{d.restricted_hits.includes(f.file) && <span style={{ color: '#c62828', marginLeft: 6, fontWeight: 600 }}>⚠ restricted</span>}</td>
                <td style={{ whiteSpace: 'nowrap', color: 'var(--text-muted)' }}><span style={{ color: '#2e7d32' }}>+{f.added || 0}</span> <span style={{ color: '#c62828' }}>-{f.removed || 0}</span></td>
                <td style={{ whiteSpace: 'nowrap' }}>{f.module}</td>
              </tr>))}
          </tbody></table>}
        {d.modules.length > 0 && <div style={{ fontSize: 12, marginTop: 6 }}>
          <b>Impacted modules:</b> {d.modules.map(m => <span key={m} style={{ display: 'inline-block', margin: '0 4px 2px 0', padding: '1px 8px', background: '#e0f2f1', color: '#004d40', borderRadius: 10 }}>{m}</span>)}
          {Object.entries(d.dependents).some(([, v]) => v.length) && <div style={{ marginTop: 3, color: 'var(--text-muted)' }}>Dependent modules (rebuilt with “with dependencies”): {Object.entries(d.dependents).map(([m, v]) => `${m} → ${v.length ? v.join(', ') : 'none'}`).join(' · ')}</div>}
        </div>}
        {d.restricted_hits.length > 0 && <div style={{ fontSize: 12, marginTop: 6, color: '#c62828' }}>
          ⚠ Restricted paths edited: build / AutoFix are blocked until approved.
          <label style={{ marginLeft: 8, color: 'var(--text)' }}><input type="checkbox" checked={!!s.approve_restricted} onChange={e => { const v = { ...s, approve_restricted: e.target.checked }; setS(v); api(url, 'PUT', v) }} /> I approve changes to restricted paths</label>
        </div>}
      </div>

      {open && <div style={{ marginTop: 8 }}>
        <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>Prompt <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>- JIRA, RCA output, steps, test, branch and restricted paths are added automatically</span></div>
        <textarea value={s.prompt} onChange={e => setS({ ...s, prompt: e.target.value })} rows={4} style={ta} />
        <div style={{ fontSize: 12, fontWeight: 600, margin: '8px 0 3px' }}>Extra instructions</div>
        <textarea value={s.extra} onChange={e => setS({ ...s, extra: e.target.value })} rows={2} style={ta} />
        <div style={{ fontSize: 12, fontWeight: 600, margin: '8px 0 3px' }}>Restricted paths <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>- “;” separated, matched as substrings of the changed file path</span></div>
        <textarea value={s.restricted} onChange={e => setS({ ...s, restricted: e.target.value })} rows={2} style={ta} />
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 8 }}>
          <label style={{ fontSize: 12 }}>Agent command <input value={s.command} onChange={e => setS({ ...s, command: e.target.value })} placeholder="blank = Claude command of AI_Agent.xlsx" style={{ ...field, width: 260 }} /></label>
          <label style={{ fontSize: 12 }}>Max AutoFix iterations <input value={s.max_iter} onChange={e => setS({ ...s, max_iter: e.target.value })} style={{ ...field, width: 50 }} /></label>
          <button className="btn btn-sm" onClick={save}>Save for this work item</button>
        </div>
      </div>}

      <Block title="Implement Fix (Claude)" j={d.agent} />
      <Block title="Build & Deploy" j={d.build} />
      <Block title={`Validate ${s.test || ''}`} j={d.validate} />
    </div>
  )
}

// Rules of one stage at workflow level (<stage name>_rules.xlsx), e.g. reproduction_analysis_rules.xlsx
function StageRules({ sid, name }) {
  const url = `${API}/stage/${sid}/rules`
  const [rules, setRules] = useState(null)
  const [file, setFile] = useState('')
  const [msg, setMsg] = useState('')
  useEffect(() => { api(url).then(r => { if (r.ok) { setRules(r.rules); setFile(r.file) } }) }, [sid])
  const save = async () => { const r = await api(url, 'PUT', { rules }); setMsg(r.ok ? 'Saved' : r.error); if (r.ok) setRules(r.rules) }
  return (
    <div style={{ padding: '8px 10px', borderTop: '1px dashed var(--border)', background: 'var(--surface)' }}>
      <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>{name} rules - stored in <code>{file}</code></div>
      {rules === null ? <span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> : <>
        {rules.length === 0 && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No rules defined for this stage yet.</div>}
        {rules.map((r, i) => (
          <div key={i} style={{ display: 'flex', gap: 6, marginBottom: 4 }}>
            <input value={r.rule} onChange={e => setRules(rules.map((x, j) => j === i ? { ...x, rule: e.target.value } : x))} placeholder="Rule" style={{ ...field, width: 240 }} />
            <input value={r.value} onChange={e => setRules(rules.map((x, j) => j === i ? { ...x, value: e.target.value } : x))} placeholder="Value" style={{ ...field, flex: 1 }} />
            <button className="btn btn-sm" style={{ ...small, color: '#c62828' }} onClick={() => setRules(rules.filter((_, j) => j !== i))}>✕</button>
          </div>))}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button className="btn btn-sm" onClick={() => setRules([...rules, { rule: '', value: '' }])}>＋ Rule</button>
          <button className="btn btn-sm btn-primary" onClick={save}>Save rules</button>
          {msg && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{msg}</span>}
        </div></>}
    </div>
  )
}

function ClonePanel({ d, itemKey, typ, reload }) {
  const proj = d.project
  const [pv, setPv] = useState(null)
  const [cps, setCps] = useState(null)            // Clone Workflow projects of this ticket
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    api(`${API}/item/${typ}/${itemKey}/clone-projects`).then(r => { setCps(r.ok ? r.projects : []); if (r.ok && r.projects.length) reload() })
    if (proj) api(`${SPRINT_API}/project-preview`, 'POST', { jira_id: itemKey, story: proj.story, issue_type: proj.issue_type }).then(setPv)
  }, [itemKey, typ, proj?.story, proj?.issue_type])
  const fv = (pv?.ok && pv.fix_versions || [])[0] || ''
  const app = ((pv?.ok && pv.rule?.application) || proj?.application || 'Payor').toLowerCase()
  const startNew = async () => {
    setBusy(true)
    let payorVersion = ''
    if (fv && app) {
      const r = await api('/api/project-management/sprint/resolve-release-branch', 'POST', { app, fix_version: fv })
      if (r.ok && r.release_branch) payorVersion = r.release_branch.replace(/^release-/i, '')
    }
    setBusy(false)
    nav2('/clone-projects/new', { state: { ticket: itemKey, payorVersion } })
  }
  const has = cps && cps.length > 0
  const clr = s => (String(s).toLowerCase() === 'completed' ? '#43a047' : /fail|abort|error/i.test(s) ? '#e53935' : '#1e88e5')
  return (
    <div style={{ border: '1px solid var(--border)', borderLeft: '4px solid #e65100', borderRadius: 8, padding: '10px 14px', margin: '12px 0', background: 'var(--surface)' }}>
      <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6 }}>🧬 Clone Workflow <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--text-muted)' }}>— brings the fix of {itemKey} to its target release</span></div>
      {!cps ? <span className="spinner" style={{ width: 12, height: 12, borderWidth: 1.5 }} /> : has ? (
        <>
          <div style={{ fontSize: 12, marginBottom: 6 }}>✓ This ticket already has {cps.length === 1 ? 'a Clone Workflow project' : `${cps.length} Clone Workflow projects`} - the stage is associated with {cps.length === 1 ? 'it' : 'the newest one'}; no new clone workflow is needed.</div>
          {cps.map((p, i) => (
            <div key={p.pid} style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, padding: '5px 0', borderTop: i ? '1px dashed var(--border)' : 'none' }}>
              <b>Project #{p.pid}</b>
              <span style={{ color: '#fff', background: clr(p.status), borderRadius: 10, padding: '1px 9px', fontSize: 11, fontWeight: 600 }}>{p.status}</span>
              <span>{p.completed_stages}/{p.total_stages} stages</span>
              <span>Release <b>{p.payor_version || p.release_branch || '—'}</b></span>
              {p.clone_branch && <span style={{ fontFamily: 'monospace', color: 'var(--text-muted)' }}>{p.clone_branch}</span>}
              {p.clone_pr_url && <a href={p.clone_pr_url} target="_blank" rel="noreferrer" style={{ color: 'var(--primary)' }}>PR ↗</a>}
              <button className="btn btn-sm btn-primary" style={{ marginLeft: 'auto', background: '#e65100', borderColor: '#e65100' }} onClick={() => nav2(`/projects/${p.pid}`)}>Open Clone Workflow project #{p.pid} ↗</button>
            </div>))}
          <div style={{ marginTop: 6 }}><button className="btn btn-sm" style={small} disabled={busy} onClick={() => { if (window.confirm(`${itemKey} already has a Clone Workflow project. Start another one anyway?`)) startNew() }}>Start another clone workflow…</button></div>
        </>
      ) : (
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12, alignItems: 'center' }}>
          <span>Ticket <b>{itemKey}</b></span>
          <span>Fix version {pv ? <b>{fv || '—'}</b> : <span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} />}</span>
          <span>Application <b>{proj?.application || app}</b></span>
          <span style={{ color: 'var(--text-muted)' }}>No Clone Workflow project exists for this ticket yet.</span>
          <button className="btn btn-sm btn-primary" style={{ marginLeft: 'auto', background: '#e65100', borderColor: '#e65100' }} disabled={busy || !pv} onClick={startNew}>{busy ? 'Opening…' : 'Start Clone Workflow ↗'}</button>
        </div>)}
      {pv && !pv.ok && <div style={{ fontSize: 12, color: '#c62828', marginTop: 6 }}>{pv.error}</div>}
    </div>
  )
}

// ── Work Item Intelligence table ─────────────────────────────────────────────────────────────────
function WorkItemTable({ cfg, reload }) {
  const nav = useNavigate()
  const wfOf = id => (cfg.workflows.find(w => w.id === id) || {}).name
  return (
    <>
      <Back to={BASE} label="Engineering Intelligence" />
      <div className="card" style={{ overflowX: 'auto' }}>
        <div style={{ fontWeight: 700, fontSize: 16, marginBottom: 10 }}>Work Item Intelligence</div>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr>{['Work Item Type', 'Primary Focus', 'Workflow', 'Owner', 'Contributors'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>
            {workflowEntries(cfg).map(e => (
              <tr key={e.key}>
                <td style={{ ...td, fontWeight: 600, color: e.extra ? 'var(--text-muted)' : undefined }}>{e.extra ? `${e.type.type} (${e.wf.name.replace(/ Workflow$/, '')})` : e.type.type}</td>
                <td style={td}>{e.extra ? 'Port an existing fix to another release' : e.type.focus}</td>
                <td style={td}>
                  <button onClick={() => nav(e.to)} style={{ background: 'none', border: 'none', color: 'var(--primary)', textDecoration: 'underline', cursor: 'pointer', fontSize: 13, padding: 0 }}>
                    {e.type.type === 'Other' ? 'Custom' : e.wf.name}
                  </button>
                </td>
                <td style={td}>{e.type.owner}</td>
                <td style={td}>{e.type.contributors}</td>
              </tr>))}
          </tbody>
        </table>
      </div>
      <StagesManager cfg={cfg} reload={reload} />
      <AnalyticsPanel />
      <RouterEditor />
    </>
  )
}

// ── custom workflow designer (Other): stages are independent building blocks ──────────────────────
function Designer({ cfg, reload, edit, onDone }) {
  const [name, setName] = useState(edit?.name || '')
  const [ids, setIds] = useState(edit?.stages || [])
  const [q, setQ] = useState('')
  const [nn, setNn] = useState('')
  const [nd, setNd] = useState('')
  const [err, setErr] = useState('')
  const byId = useMemo(() => Object.fromEntries(cfg.stages.map(s => [s.id, s])), [cfg])
  const move = (i, d) => setIds(a => { const b = [...a], j = i + d; if (j < 0 || j >= b.length) return a; [b[i], b[j]] = [b[j], b[i]]; return b })
  const addStage = async () => {
    const d = await api(`${API}/stage`, 'POST', { name: nn, description: nd })
    if (!d.ok) { setErr(d.error); return }
    setNn(''); setNd(''); setErr(''); setIds(a => [...a, d.stage.id]); reload()
  }
  const save = async () => {
    const d = await api(`${API}/workflow`, 'POST', { id: edit?.id, name, stages: ids })
    if (!d.ok) { setErr(d.error); return }
    setErr(''); await reload(); onDone(d.id)
  }
  const cat = cfg.stages.filter(s => !q || s.name.toLowerCase().includes(q.toLowerCase()))
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 8 }}>{edit ? `Edit workflow - ${edit.name}` : 'Custom workflow designer'}</div>
      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
        <div style={{ flex: '1 1 320px', minWidth: 260 }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Stage catalog <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>(click to add; reusable in any workflow)</span></div>
          <input value={q} onChange={e => setQ(e.target.value)} placeholder="Filter stages…" style={{ ...field, width: '100%', marginBottom: 6 }} />
          <div style={{ maxHeight: 300, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
            {cat.map(s => (
              <div key={s.id} onClick={() => setIds(a => [...a, s.id])} title={s.description} style={{ padding: '5px 10px', fontSize: 12, cursor: 'pointer', borderBottom: '1px solid var(--border)', display: 'flex', gap: 8 }}>
                <span style={{ flex: 1 }}>{s.name}</span><span style={{ color: 'var(--primary)' }}>＋</span>
              </div>))}
          </div>
          <div style={{ marginTop: 8, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <input value={nn} onChange={e => setNn(e.target.value)} placeholder="New stage name" style={{ ...field, flex: '1 1 140px' }} />
            <input value={nd} onChange={e => setNd(e.target.value)} placeholder="What it covers (optional)" style={{ ...field, flex: '2 1 180px' }} />
            <button className="btn btn-sm" disabled={!nn.trim()} onClick={addStage}>+ Create stage</button>
          </div>
        </div>
        <div style={{ flex: '1 1 320px', minWidth: 260 }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Workflow name</div>
          <input value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Production Support Analysis" style={{ ...field, width: '100%', marginBottom: 8 }} />
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Stages in order ({ids.length})</div>
          <div style={{ maxHeight: 300, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
            {ids.length === 0 && <div style={{ padding: 14, fontSize: 12, color: 'var(--text-muted)' }}>Add stages from the catalog.</div>}
            {ids.map((id, i) => (
              <div key={i} style={{ display: 'flex', gap: 6, alignItems: 'center', padding: '4px 10px', borderBottom: '1px solid var(--border)', fontSize: 12 }}>
                <span style={{ width: 20, color: 'var(--text-muted)' }}>{i + 1}</span><span style={{ flex: 1 }}>{byId[id]?.name || id}</span>
                <button className="btn btn-sm" style={{ padding: '0 6px' }} onClick={() => move(i, -1)} disabled={i === 0}>▲</button>
                <button className="btn btn-sm" style={{ padding: '0 6px' }} onClick={() => move(i, 1)} disabled={i === ids.length - 1}>▼</button>
                <button className="btn btn-sm btn-danger" style={{ padding: '0 6px' }} onClick={() => setIds(a => a.filter((_, j) => j !== i))}>✕</button>
              </div>))}
          </div>
        </div>
      </div>
      {err && <div className="alert alert-error" style={{ marginTop: 8, fontSize: 12 }}>{err}</div>}
      <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
        <button className="btn btn-sm btn-primary" disabled={!name.trim() || !ids.length} onClick={save}>Save workflow</button>
        <button className="btn btn-sm" onClick={() => onDone(null)}>Cancel</button>
      </div>
    </div>
  )
}

// ── workflow home: its stages, the work items created from it ─────────────────────────────────────
function WorkflowHome({ cfg, reload, typeSlug }) {
  const nav = useNavigate()
  const t = cfg.types.find(x => SLUG[x.type] === typeSlug)
  const [items, setItems] = useState(null)
  const [key, setKey] = useState('')
  const [title, setTitle] = useState('')
  const [wid, setWid] = useState('')
  const [openWf, setOpenWf] = useState('')
  const [rulesFor, setRulesFor] = useState('')
  const [openG, setOpenG] = useState({})          // expanded quarter groups (collapsed by default)
  const [err, setErr] = useState('')
  const [designer, setDesigner] = useState(null)       // null | {} (new) | workflow (edit)
  const isOther = t?.type === 'Other'
  const only = new URLSearchParams(useLocation().search).get('wf')           // ?wf=<workflow id>: that workflow of the type only
  const typeWfs = isOther ? cfg.workflows.filter(w => !w.builtin) : cfg.workflows.filter(w => w.builtin && w.type === t?.type)
  const wfs = only && typeWfs.some(w => w.id === only) ? typeWfs.filter(w => w.id === only) : typeWfs
  const loadItems = useCallback(() => { if (t) api(`${API}/items?type=${t.type}`).then(d => setItems(d.ok ? d.items.filter(i => !only || i.workflow_id === only || !typeWfs.some(w => w.id === only)) : [])) }, [t?.type, only])
  useEffect(() => { loadItems() }, [loadItems])
  useEffect(() => { if (wfs.length && !wfs.some(w => w.id === wid)) setWid(wfs[0].id) }, [wfs.map(w => w.id).join()])
  if (!t) return <div className="alert alert-error">Unknown work item type.</div>
  const names = Object.fromEntries(cfg.stages.map(s => [s.id, s.name]))
  const mutedIds = new Set(cfg.stages.filter(s => s.muted).map(s => s.id))
  const qOf = c => { const m = /^(\d{4})-(\d{2})/.exec(c || ''); return m ? `Q${Math.ceil(+m[2] / 3)} ${m[1]}` : 'Undated' }
  const nowQ = `Q${Math.ceil((new Date().getMonth() + 1) / 3)} ${new Date().getFullYear()}`
  const groups = (() => {
    const its = items || []
    const g = [{ id: 'sprint', label: 'Current Sprint Work Items', always: true, items: its.filter(i => i.current_sprint) }]
    const rest = its.filter(i => !i.current_sprint)
    const qs = [...new Set(rest.map(i => qOf(i.created)))].filter(q => q !== nowQ)
    const sortKey = q => { const m = /^Q(\d) (\d{4})$/.exec(q); return m ? +m[2] * 10 + +m[1] : 0 }
    qs.sort((a, b) => sortKey(b) - sortKey(a))
    g.push({ id: 'q-cur', label: `Current Quarter Work Items (${nowQ})`, items: rest.filter(i => qOf(i.created) === nowQ) })
    qs.forEach(q => g.push({ id: 'q-' + q, label: `Previous Quarter Work Items (${q})`, items: rest.filter(i => qOf(i.created) === q) }))
    return g
  })()
  const create = async () => {
    const d = await api(`${API}/item`, 'POST', { type: t.type, key, title, workflow_id: wid || wfs[0]?.id })
    if (!d.ok) { setErr(d.error); return }
    nav(`${BASE}/work-items/${typeSlug}/${d.item.key}`)
  }
  const del = async k => { if (window.confirm(`Delete ${k} and its saved workflow state?`)) { await api(`${API}/item/${t.type}/${k}`, 'DELETE'); loadItems() } }
  return (
    <>
      <Back to={`${BASE}/work-items`} label="Work Item Intelligence" />
      <div style={{ fontWeight: 700, fontSize: 18, marginBottom: 4 }}>{isOther ? 'Other - custom workflows' : wfs.length === 1 ? wfs[0].name : `${t.type} workflows`}</div>
      <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 12 }}>{t.type} · {t.focus || 'Custom'}{t.owner ? ` · Owner: ${t.owner}` : ''}</div>

      {wfs.map(w => (
        <div key={w.id} className="card" style={{ marginBottom: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
            <b style={{ fontSize: 14, cursor: 'pointer' }} title="Click to mute / unmute stages" onClick={() => setOpenWf(o => o === w.id ? '' : w.id)}>{openWf === w.id ? '▾' : '▸'} {w.name}</b>
            {isOther && <><button className="btn btn-sm" style={{ marginLeft: 'auto' }} onClick={() => setDesigner(w)}>✎ Edit</button>
              <button className="btn btn-sm btn-danger" onClick={async () => { if (window.confirm(`Delete workflow "${w.name}"? Existing work items keep their saved state.`)) { await api(`${API}/workflow/${w.id}`, 'DELETE'); reload() } }}>🗑</button></>}
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center', fontSize: 12 }}>
            {w.stages.map((s, i) => <span key={i} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}><span title={mutedIds.has(s) ? 'Muted' : 'Active'} style={{ padding: '2px 8px', borderRadius: 10, ...(mutedIds.has(s) ? { border: '1px solid #bcaaa4', background: '#efebe9', color: '#8d6e63', textDecoration: 'line-through' } : { border: '1px solid #81c784', background: '#e8f5e9', color: '#2e7d32' }) }}>{i + 1}. {names[s] || s}</span>{i < w.stages.length - 1 && <span style={{ color: 'var(--text-muted)' }}>→</span>}</span>)}
          </div>
          {openWf === w.id && (
            <div style={{ marginTop: 8, border: '1px solid var(--border)', borderRadius: 6 }}>
              <div style={{ fontSize: 11, color: 'var(--text-muted)', padding: '4px 10px' }}>A muted stage is skipped (0 time) and not shown to the developer on any ticket.</div>
              {w.stages.map((sid, ix) => { const c = cfg.stages.find(x => x.id === sid) || { id: sid, name: sid }; return (
                <Fragment key={sid}><div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 10px', borderTop: '1px solid var(--border)', fontSize: 12, background: c.muted ? '#efebe9' : '#e8f5e9', borderLeft: `4px solid ${c.muted ? '#bcaaa4' : '#43a047'}`, color: c.muted ? '#8d6e63' : '#2e7d32' }}>
                  <span style={{ flex: 1, textDecoration: c.muted ? 'line-through' : 'none' }}>{c.name}</span>
                  {c.muted && <span style={{ fontSize: 11, color: '#8d6e63', fontWeight: 600 }}>MUTED</span>}
                  {[-1, 1].map(dir => <button key={dir} className="btn btn-sm" style={small} title={dir < 0 ? 'Move up' : 'Move down'} disabled={ix + dir < 0 || ix + dir >= w.stages.length}
                    onClick={async () => { const a = [...w.stages]; [a[ix], a[ix + dir]] = [a[ix + dir], a[ix]]; await api(`${API}/workflow/${w.id}/order`, 'POST', { stages: a }); reload() }}>{dir < 0 ? '▲' : '▼'}</button>)}
                  <button className="btn btn-sm" style={small} onClick={async () => { await api(`${API}/stage/${sid}/mute`, 'POST', { muted: !c.muted }); reload() }}>{c.muted ? '🔈 Unmute' : '🔇 Mute'}</button>
                  <button className="btn btn-sm" style={small} onClick={() => setRulesFor(r => r === `${w.id}/${sid}` ? '' : `${w.id}/${sid}`)}>⚙ Configure</button>
                </div>{rulesFor === `${w.id}/${sid}` && <StageRules sid={sid} name={c.name} />}</Fragment>) })}
            </div>)}
        </div>))}

      {isOther && !designer && <button className="btn btn-sm btn-primary" style={{ marginBottom: 12 }} onClick={() => setDesigner({})}>＋ Design a custom workflow</button>}
      {isOther && designer && <Designer cfg={cfg} reload={reload} edit={designer.id ? designer : null} onDone={id => { setDesigner(null); if (id) setWid(id) }} />}

      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8 }}>New {t.type === 'Other' ? 'work item' : t.type}</div>
        {wfs.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>Design a custom workflow first - a work item is created from a workflow.</div> : (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input value={key} onChange={e => setKey(e.target.value)} placeholder={isOther ? 'PAYSUST-210790' : 'PAYOR-211607'} style={{ ...field, width: 170, textTransform: 'uppercase' }} />
            <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Title (optional)" style={{ ...field, flex: '1 1 240px' }} />
            {wfs.length > 1 && <select value={wid} onChange={e => setWid(e.target.value)} style={field}>{wfs.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select>}
            <button className="btn btn-sm btn-primary" disabled={!key.trim()} onClick={create}>Create &amp; open</button>
          </div>)}
        {err && <div className="alert alert-error" style={{ marginTop: 8, fontSize: 12 }}>{err}</div>}
      </div>

      <div className="card" style={{ overflowX: 'auto' }}>
        <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>{t.type} work items {items ? `(${items.length})` : ''}</div>
        {items === null ? <span className="spinner" /> : items.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>None yet.</div> : (
          <>{groups.map(g => {
            const open = g.always || !!openG[g.id]
            return (
              <div key={g.id} style={{ marginBottom: 8, border: '1px solid var(--border)', borderRadius: 6 }}>
                <div onClick={() => !g.always && setOpenG(o => ({ ...o, [g.id]: !o[g.id] }))} style={{ padding: '6px 10px', fontWeight: 600, fontSize: 13, background: 'var(--surface2)', cursor: g.always ? 'default' : 'pointer' }}>
                  {g.always ? '' : open ? '▾ ' : '▸ '}{g.label} ({g.items.length})
                </div>
                {open && (g.items.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)', padding: '6px 10px' }}>None.</div> : (
                  <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead><tr>{['Key', 'Title', ...(wfs.length > 1 || isOther ? ['Workflow'] : []), 'Progress', 'Created', ''].map((h, i) => <th key={i} style={th}>{h}</th>)}</tr></thead>
                    <tbody>{g.items.map(it => (
                      <tr key={it.key}>
                        <td style={td}><button onClick={() => nav(`${BASE}/work-items/${typeSlug}/${it.key}`)} style={{ background: 'none', border: 'none', color: 'var(--primary)', textDecoration: 'underline', cursor: 'pointer', fontWeight: 600, padding: 0 }}>{it.key}</button></td>
                        <td style={td}>{it.title}</td>
                        {(wfs.length > 1 || isOther) && <td style={td}>{it.workflow}</td>}
                        <td style={td}><Progress done={it.done} total={it.total} /></td>
                        <td style={{ ...td, whiteSpace: 'nowrap' }}>{it.created}</td>
                        <td style={td}><button className="btn btn-sm btn-danger" onClick={() => del(it.key)}>🗑</button></td>
                      </tr>))}</tbody>
                  </table>))}
              </div>)
          })}</>)}
      </div>
    </>
  )
}

// ── one work item: Workflow View | Stage View | Saved State | Notes | Generated Artifacts ─────────────
function ItemWorkflow({ cfg, typeSlug, itemKey }) {
  const t = cfg.types.find(x => SLUG[x.type] === typeSlug)
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState('workflow')
  const [sel, setSel] = useState(0)
  const loc0 = useLocation()                     // coming back from App Development: reopen the stage the user left
  const [draft, setDraft] = useState(null)         // stage being edited
  const [notes, setNotes] = useState('')
  const [msg, setMsg] = useState('')
  const [art, setArt] = useState({ name: '', content: '' })
  const [view, setView] = useState(null)

  const apply = r => { if (r.ok) { setD(r); setErr('') } else setErr(r.error || 'Failed') ; return r.ok }
  useEffect(() => { api(`${API}/item/${t.type}/${itemKey}`).then(r => { if (apply(r)) setNotes(r.notes) }) }, [t.type, itemKey])
  const openedRef = useRef(false)
  useEffect(() => {
    const sid = loc0.state?.openStage
    if (!d || openedRef.current || !sid) return
    openedRef.current = true
    const i = d.stages.findIndex(x => x.id === sid)
    if (i >= 0) { setSel(i); setTab('stage') }
  }, [d])
  const stage = d?.stages[sel]
  useEffect(() => { if (stage) setDraft({ status: stage.status, checks: stage.checks || {}, notes: stage.notes, output: stage.output }) }, [d, sel])
  if (err && !d) return <><Back to={`${BASE}/work-items/${typeSlug}`} label={`${t.type} workflow`} /><div className="alert alert-error">{err}</div></>
  if (!d) return <span className="spinner" />

  const done = d.stages.filter(s => s.status === 'Completed' || s.status === 'Skipped').length
  const flash = m => { setMsg(m); setTimeout(() => setMsg(''), 2500) }
  const saveStage = async (next) => {
    const r = await api(`${API}/item/${t.type}/${itemKey}/stage/${stage.id}`, 'PUT', draft)
    if (apply(r)) { flash('Saved'); if (next && sel < d.stages.length - 1) setSel(sel + 1) }
  }
  const tabBtn = (k, l) => <button key={k} onClick={() => setTab(k)} style={{ padding: '7px 16px', fontSize: 13, cursor: 'pointer', background: 'none', border: 'none', fontWeight: tab === k ? 700 : 500,
    color: tab === k ? 'var(--primary)' : 'var(--text-muted)', borderBottom: tab === k ? '2px solid var(--primary)' : '2px solid transparent' }}>{l}</button>

  return (
    <>
      <Back to={`${BASE}/work-items/${typeSlug}`} label={`${t.type === 'Other' ? 'Other' : d.workflow.name} - work items`} />
      <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', marginBottom: 6 }}>
        <span style={{ fontWeight: 700, fontSize: 20 }}>{d.meta.Key}</span>
        <span style={{ fontSize: 14 }}>{d.meta.Title}</span>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{d.workflow.name} · {t.type}</span>
        <button className="btn btn-sm" title={d.folder} onClick={() => api(`${API}/item/${t.type}/${itemKey}/open`, 'POST', {})}>📂 Open project location</button>
        <span style={{ marginLeft: 'auto' }}><Progress done={done} total={d.stages.length} /></span>
      </div>
      {d.project && (
        <div className="card" style={{ padding: '8px 14px', marginBottom: 10 }}>
          <div style={{ display: 'flex', gap: 18, flexWrap: 'wrap', fontSize: 12, alignItems: 'center' }}>
            {d.project.fields.filter(([k, v]) => v && k !== 'JIRA ID' && k !== 'Story').map(([k, v]) => (
              <div key={k}><span style={{ fontSize: 10, fontWeight: 600, color: 'var(--text-muted)', textTransform: 'uppercase' }}>{k}&nbsp;</span>
                {k === 'Application' && APP_SLUG[v.toUpperCase()] ? <button className="btn btn-sm" style={{ ...small, color: '#1565c0' }} onClick={() => nav2(`/local-app/${APP_SLUG[v.toUpperCase()]}`)}>{v} ↗</button> : <b style={{ fontWeight: 500 }}>{v}</b>}</div>))}
            <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
              {d.project.jira_url && <a className="btn btn-sm" href={d.project.jira_url} target="_blank" rel="noreferrer">Jira ↗</a>}
              <button className="btn btn-sm btn-primary" title="Open this story in Sprint > My Stories"
                onClick={() => nav2('/project-management/sprint', { state: { openSprint: d.project.sprint_file ? { file: d.project.sprint_file, name: d.project.sprint_file.replace(/\.xlsx$/i, ''), _openTab: 'My Stories', _highlightJira: itemKey } : null } })}>Sprint › My Stories ↗</button>
            </span>
          </div>
          {d.project.story && <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>{d.project.story}</div>}
          <ReleaseInfo itemKey={itemKey} proj={d.project} />
        </div>)}
      {msg && <div style={{ fontSize: 12, color: '#2e7d32', marginBottom: 6 }}>✓ {msg}</div>}
      {err && <div className="alert alert-error" style={{ fontSize: 12, marginBottom: 6 }}>{err}</div>}
      <div style={{ display: 'flex', borderBottom: '1px solid var(--border)', marginBottom: 14, flexWrap: 'wrap' }}>
        {tabBtn('workflow', 'Workflow View')}{tabBtn('stage', 'Stage View')}{tabBtn('state', 'Saved State')}{tabBtn('notes', 'Notes')}{tabBtn('artifacts', `Generated Artifacts (${d.artifacts.length})`)}
      </div>

      {tab === 'workflow' && (
        <div style={{ maxWidth: 560 }}>
          {d.stages.map((s, i) => (
            <div key={s.id}>
              <div onClick={() => { setSel(i); setTab('stage') }} title="Open this stage" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 14px', cursor: 'pointer', border: '1px solid var(--border)',
                borderLeft: `5px solid ${STATUS_CLR[s.status]}`, borderRadius: 8, background: 'var(--surface)' }}>
                <span style={{ width: 24, height: 24, borderRadius: '50%', background: STATUS_CLR[s.status], color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 700 }}>{s.status === 'Completed' ? '✓' : s.n}</span>
                <span style={{ flex: 1, fontWeight: 600, fontSize: 13 }}>{s.name}</span>
                {s.checklist.length > 0 && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{s.checklist.filter(c => s.checks[c]).length}/{s.checklist.length}</span>}
                {s.muted && <span title="Muted stage - skipped, takes 0 time" style={{ fontSize: 11, color: '#8d6e63', fontWeight: 600 }}>🔇 muted · 0 min</span>}
                <Badge status={s.status} />
              </div>
              {i < d.stages.length - 1 && <div style={{ textAlign: 'center', color: 'var(--text-muted)', lineHeight: '18px' }}>↓</div>}
            </div>))}
        </div>)}

      {tab === 'stage' && stage && draft && (
        <div className="card">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-sm" disabled={sel === 0} onClick={() => setSel(sel - 1)}>◀ Previous</button>
            <select value={sel} onChange={e => setSel(Number(e.target.value))} style={{ ...field, minWidth: 260 }}>{d.stages.map((s, i) => <option key={s.id} value={i}>{s.n}. {s.name} — {s.status}</option>)}</select>
            <button className="btn btn-sm" disabled={sel === d.stages.length - 1} onClick={() => setSel(sel + 1)}>Next ▶</button>
            <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-muted)' }}>{stage.updated ? `Updated ${stage.updated}` : 'Not saved yet'}</span>
          </div>
          <div style={{ fontWeight: 700, fontSize: 16 }}>{stage.n}. {stage.name}</div>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '4px 0 10px' }}>{stage.description}</div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-sm" title={stage.folder} onClick={() => api(`${API}/item/${t.type}/${itemKey}/open`, 'POST', { stage: stage.id })}>📂 Open stage location</button>
            <button className="btn btn-sm" onClick={async () => { const r = await api(`${API}/item/${t.type}/${itemKey}/stage/${stage.id}/publish`, 'POST', {}); if (apply(r)) flash('Published to JIRA as a comment') }}>⬆ Publish to JIRA</button>
            {stage.published?.length > 0 && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Published {stage.published.length}× · last {stage.published[stage.published.length - 1].at}</span>}
          </div>
          {stage.assoc && <AssocPanel itemKey={itemKey} typ={t.type} />}
          {stage.clone && <ClonePanel d={d} itemKey={itemKey} typ={t.type} reload={() => api(`${API}/item/${t.type}/${itemKey}`).then(apply)} />}
          {stage.branching && <BranchPanel d={d} itemKey={itemKey} reload={() => api(`${API}/item/${t.type}/${itemKey}`).then(apply)} />}
          {stage.id === 'reproduction' && <ReproSteps itemKey={itemKey} typ={t.type} />}
          {stage.id === 'root_cause' && <ObsToggles itemKey={itemKey} typ={t.type} />}
          {stage.id === 'root_cause' && <ItRunner itemKey={itemKey} typ={t.type} stage="root_cause" label="Root Cause Analysis" />}
          {stage.id === 'root_cause' && <RcaPanel itemKey={itemKey} typ={t.type} />}
          {stage.id === 'review_pr' && <ReviewPanel itemKey={itemKey} typ={t.type} />}
          {stage.id === 'fix_implementation' && t.type === 'Bug' && <FixPanel itemKey={itemKey} typ={t.type} />}
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' }}>
            <label style={{ fontSize: 12 }}>Status{' '}
              <select value={draft.status} onChange={e => setDraft({ ...draft, status: e.target.value })} style={field}>{cfg.statuses.map(s => <option key={s}>{s}</option>)}</select></label>
            {stage.checklist.map(c => (
              <label key={c} style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                <input type="checkbox" checked={!!draft.checks[c]} onChange={e => setDraft({ ...draft, checks: { ...draft.checks, [c]: e.target.checked } })} /> {c}</label>))}
          </div>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 3 }}>Findings / output</div>
          <textarea rows={9} value={draft.output} onChange={e => setDraft({ ...draft, output: e.target.value })} style={{ ...field, width: '100%', fontFamily: 'monospace' }} />
          <div style={{ fontSize: 12, fontWeight: 600, margin: '8px 0 3px' }}>Stage notes</div>
          <textarea rows={3} value={draft.notes} onChange={e => setDraft({ ...draft, notes: e.target.value })} style={{ ...field, width: '100%' }} />
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button className="btn btn-sm btn-primary" onClick={() => saveStage(false)}>Save</button>
            <button className="btn btn-sm" onClick={() => { setDraft({ ...draft, status: 'Completed' }); setTimeout(() => saveStage(true), 0) }}>Save as completed &amp; next ▶</button>
          </div>
        </div>)}

      {tab === 'state' && (
        <div className="card" style={{ overflowX: 'auto' }}>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 8 }}>Saved in <code>{d.folder}</code>: <code>{itemKey}_workflow.xlsx</code> (workflow, stages, stage detail, notes), one folder per stage, <code>analysis.json</code>, <code>recommendations.json</code>, <code>artifacts\</code></div>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>{['#', 'Stage', 'Status', 'Started', 'Completed', 'Updated'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{d.stages.map((s, i) => (
              <tr key={s.id} onClick={() => { setSel(i); setTab('stage') }} style={{ cursor: 'pointer' }}>
                <td style={td}>{s.n}</td><td style={td}>{s.name}</td><td style={td}><Badge status={s.status} /></td><td style={td}>{s.started}</td><td style={td}>{s.completed}</td><td style={td}>{s.updated}</td></tr>))}</tbody>
          </table>
        </div>)}

      {tab === 'notes' && (
        <div className="card">
          <textarea rows={12} value={notes} onChange={e => setNotes(e.target.value)} placeholder="Notes for this work item…" style={{ ...field, width: '100%' }} />
          <div style={{ marginTop: 8 }}><button className="btn btn-sm btn-primary" onClick={async () => { if (apply(await api(`${API}/item/${t.type}/${itemKey}/notes`, 'PUT', { notes }))) flash('Notes saved') }}>Save notes</button></div>
          {d.recommendations.length > 0 && <>
            <div style={{ fontWeight: 600, fontSize: 13, margin: '14px 0 6px' }}>Recommendations (recommendations.json)</div>
            {d.recommendations.map(r => <div key={r.stage} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: '6px 10px', marginBottom: 6 }}>
              <div style={{ fontSize: 12, fontWeight: 600 }}>{r.name} <span style={{ color: 'var(--text-muted)', fontWeight: 400 }}>· {r.updated}</span></div><div style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>{r.text}</div></div>)}
          </>}
        </div>)}

      {tab === 'artifacts' && (
        <div className="card">
          <div style={{ display: 'flex', gap: 8, marginBottom: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <button className="btn btn-sm btn-primary" onClick={async () => { if (apply(await api(`${API}/item/${t.type}/${itemKey}/artifact`, 'POST', { generate: true }))) flash('Summary report generated') }}>⚙ Generate summary report</button>
            <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>Compiles every stage, its output and the notes into a Markdown file in <code>artifacts\</code>.</span>
          </div>
          {d.artifacts.length === 0 ? <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 10 }}>No artifacts yet.</div> : (
            <table style={{ width: '100%', borderCollapse: 'collapse', marginBottom: 10 }}>
              <thead><tr>{['File', 'Size', 'Modified', ''].map((h, i) => <th key={i} style={th}>{h}</th>)}</tr></thead>
              <tbody>{d.artifacts.map(a => (
                <tr key={a.name}><td style={{ ...td, fontFamily: 'monospace' }}>{a.name}</td><td style={td}>{a.size} B</td><td style={td}>{a.modified}</td>
                  <td style={{ ...td, whiteSpace: 'nowrap' }}>
                    <button className="btn btn-sm" onClick={async () => { const r = await api(`${API}/item/${t.type}/${itemKey}/artifact/${encodeURIComponent(a.name)}`); if (r.ok) setView(r) }}>View</button>{' '}
                    <button className="btn btn-sm btn-danger" onClick={async () => { if (window.confirm(`Delete ${a.name}?`)) apply(await api(`${API}/item/${t.type}/${itemKey}/artifact/${encodeURIComponent(a.name)}`, 'DELETE')) }}>🗑</button></td></tr>))}</tbody>
            </table>)}
          {view && <div style={{ marginBottom: 10 }}>
            <div style={{ fontWeight: 600, fontSize: 12, marginBottom: 3 }}>{view.name} <button className="btn btn-sm" style={{ marginLeft: 8 }} onClick={() => setView(null)}>Close</button></div>
            <pre style={{ margin: 0, padding: 10, background: 'var(--bg)', border: '1px solid var(--border)', borderRadius: 6, whiteSpace: 'pre-wrap', maxHeight: 360, overflow: 'auto', fontSize: 12 }}>{view.content}</pre></div>}
          <div style={{ fontWeight: 600, fontSize: 12, marginBottom: 4 }}>Add an artifact</div>
          <input value={art.name} onChange={e => setArt({ ...art, name: e.target.value })} placeholder="file name, e.g. rca.md" style={{ ...field, width: 260, marginBottom: 6 }} />
          <textarea rows={5} value={art.content} onChange={e => setArt({ ...art, content: e.target.value })} placeholder="Content" style={{ ...field, width: '100%', fontFamily: 'monospace' }} />
          <div style={{ marginTop: 6 }}><button className="btn btn-sm" disabled={!art.name.trim()} onClick={async () => { if (apply(await api(`${API}/item/${t.type}/${itemKey}/artifact`, 'POST', art))) { setArt({ name: '', content: '' }); flash('Artifact saved') } }}>Save artifact</button></div>
        </div>)}
    </>
  )
}

export default function EngineeringIntelligencePage() {
  const loc = useLocation()
  nav2 = useNavigate()
  const [cfg, setCfg] = useState(null)
  const [err, setErr] = useState('')
  const reload = useCallback(async () => { const d = await api(`${API}/config`); if (d.ok) setCfg(d); else setErr(d.error || 'Failed to load') }, [])
  useEffect(() => { reload() }, [reload])
  const parts = loc.pathname.slice(BASE.length).split('/').filter(Boolean)    // [] | ['work-items'] | ['work-items', type] | ['work-items', type, KEY]
  return (
    <div>
      <div className="page-header"><h1 className="page-title">Engineering Intelligence</h1></div>
      {err && <div className="alert alert-error">{err}</div>}
      {!cfg ? (!err && <span className="spinner" />) : parts.length === 0 ? <Landing cfg={cfg} />
        : parts[0] !== 'work-items' ? <Landing cfg={cfg} />
        : parts.length === 1 ? <WorkItemTable cfg={cfg} reload={reload} />
        : parts.length === 2 ? <WorkflowHome cfg={cfg} reload={reload} typeSlug={parts[1]} />
        : <ItemWorkflow key={parts[1] + parts[2]} cfg={cfg} typeSlug={parts[1]} itemKey={parts[2].toUpperCase()} />}
    </div>
  )
}
