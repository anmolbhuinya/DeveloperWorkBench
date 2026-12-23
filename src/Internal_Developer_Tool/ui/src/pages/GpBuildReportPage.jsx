import { useState, useEffect, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'

const JOB_API = '/api/project-management/sonar-report'
const sel = { fontSize: 12, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--border)', background: 'var(--surface)', color: 'var(--text)' }
const post = (p, body) => fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(r => r.json())
const FAIL = '#e53935', PASS = '#4caf50'

export default function GpBuildReportPage() {
  const [sp] = useSearchParams()
  const [url, setUrl] = useState(sp.get('url') || localStorage.getItem('gpbr.url') || '')
  const [app, setApp] = useState(sp.get('app') || 'Payor')
  const [apps, setApps] = useState(['Payor'])
  const [rep, setRep] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [cfg, setCfg] = useState(null)
  const [showCfg, setShowCfg] = useState(false)
  const [job, setJob] = useState(null)       // { id, status, output, pushed, msg }
  const pre = useRef(null)

  useEffect(() => {
    fetch('/api/tools/gp-build-report/config').then(r => r.json()).then(d => d.ok && setCfg(d)).catch(() => {})
    fetch('/api/tools/gp-run/config').then(r => r.json()).then(d => { const a = (d.apps || []).map(x => x.application).filter(Boolean); if (a.length) setApps(a) }).catch(() => {})
    if (url.trim()) load(url)
  }, [])   // eslint-disable-line
  useEffect(() => { const a = sp.get('app'); if (a) { const m = apps.find(x => x.toLowerCase() === a.toLowerCase()); if (m) setApp(m) } }, [apps, sp])

  async function load(u) {
    const t = (u || url).trim(); if (!t) return
    setBusy(true); setErr(''); setRep(null); setJob(null)
    try {
      const d = await post('/api/tools/gp-build-report/report', { url: t })
      if (d.ok) { setRep(d); localStorage.setItem('gpbr.url', t) } else setErr(d.error || 'Failed')
    } catch { setErr('Could not reach the server.') }
    setBusy(false)
  }
  const saveCfg = c => { setCfg(c); post('/api/tools/gp-build-report/config', c).catch(() => {}) }
  const setStage = (i, k, v) => setCfg(c => ({ ...c, stages: c.stages.map((s, j) => j === i ? { ...s, [k]: v } : s) }))

  // AI fix job polling
  useEffect(() => {
    if (!job || job.status !== 'running') return
    const id = setInterval(async () => {
      try { const d = await (await fetch(`${JOB_API}/ai-job/${job.id}`)).json(); if (d.ok) setJob(j => ({ ...j, status: d.status, output: d.output || '', follow: d.follow })) } catch { /* keep */ }
    }, 3000)
    return () => clearInterval(id)
  }, [job?.id, job?.status])
  useEffect(() => { if (pre.current) pre.current.scrollTop = pre.current.scrollHeight }, [job?.output])

  async function fix() {
    setErr('')
    const d = await post('/api/tools/gp-build-report/fix', { url: rep.url, app })
    if (!d.ok) { setErr(d.error || 'Could not start the AI fix'); return }
    setJob({ id: d.job_id, status: 'running', output: '' })
  }
  async function push() {
    const d = await post(`${JOB_API}/ai-push/${job.id}`, { what: 'UTs fixed' })
    setJob(j => ({ ...j, msg: d.ok ? `Pushed: ${d.message} (${d.branch})` : `Push failed: ${d.error || ''} ${d.output || ''}`, pushed: !!d.ok }))
  }
  async function abort() { await post(`${JOB_API}/ai-abort/${job.id}`, {}) }

  const ut = rep?.ut
  return (
    <div style={{ padding: 20, maxWidth: 1200 }}>
      <h2 style={{ marginTop: 0 }}>GP Build Report</h2>
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <input style={{ ...sel, flex: 1, minWidth: 360 }} placeholder="GP job URL, e.g. http://10.192.250.16/job/apache/job/payor-end-to-end/1332/"
            value={url} onChange={e => setUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && load()} />
          <select style={sel} value={app} onChange={e => setApp(e.target.value)} title="Application the fix is applied to">{apps.map(a => <option key={a}>{a}</option>)}</select>
          <button className="btn btn-primary" onClick={() => load()} disabled={busy || !url.trim()}>{busy ? 'Loading…' : 'Get build report'}</button>
          <button className="btn" onClick={() => setShowCfg(v => !v)} title="Configuration">⚙ Config</button>
        </div>
        {showCfg && cfg && (
          <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--border)', fontSize: 12 }}>
            <label>Build status URL (appended to the Jenkins URL)<br /><input style={{ ...sel, width: 320 }} value={cfg.status_suffix} onChange={e => setCfg({ ...cfg, status_suffix: e.target.value })} /></label>
            <div style={{ fontWeight: 600, margin: '10px 0 4px' }}>Stages</div>
            <table style={{ fontSize: 12 }}><thead><tr><th align="left">Stage</th><th align="left">Message</th><th align="left">Log URL</th><th align="left">Badge text</th><th /></tr></thead><tbody>
              {cfg.stages.map((s, i) => (
                <tr key={i}>
                  <td><input style={{ ...sel, width: 110 }} value={s.stage} onChange={e => setStage(i, 'stage', e.target.value)} placeholder="Build" /></td>
                  <td><input style={{ ...sel, width: 200 }} value={s.message} onChange={e => setStage(i, 'message', e.target.value)} placeholder="UTs BUILD FAILURE" /></td>
                  <td><input style={{ ...sel, width: 220 }} value={s.log_suffix} onChange={e => setStage(i, 'log_suffix', e.target.value)} placeholder="artifact/UTs-build.log" /></td>
                  <td><input style={{ ...sel, width: 100 }} value={s.label} onChange={e => setStage(i, 'label', e.target.value)} placeholder="UT Failed" /></td>
                  <td><button className="btn btn-sm" onClick={() => setCfg({ ...cfg, stages: cfg.stages.filter((_, j) => j !== i) })}>✕</button></td>
                </tr>))}
            </tbody></table>
            <div style={{ marginTop: 8, display: 'flex', gap: 8 }}>
              <button className="btn btn-sm" onClick={() => setCfg({ ...cfg, stages: [...cfg.stages, { stage: '', message: '', log_suffix: '', label: 'UT Failed' }] })}>+ Add stage</button>
              <button className="btn btn-sm btn-primary" onClick={() => saveCfg(cfg)}>Save</button>
            </div>
          </div>
        )}
      </div>
      {err && <div className="alert alert-error">{err}</div>}
      {rep && (
        <>
          <div className="card" style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
              <b>Build</b> <a href={rep.url} target="_blank" rel="noreferrer" className="mono" style={{ fontSize: 12 }}>{rep.url}</a>
              <span style={{ color: String(rep.status).toUpperCase() === 'SUCCESS' ? PASS : FAIL }}>{rep.status}</span>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {rep.stages.map(s => {
                const bad = ['FAILED', 'FAILURE'].includes(String(s.status).toUpperCase())
                return <span key={s.name} title={s.message} style={{ fontSize: 11, padding: '2px 8px', borderRadius: 10, border: `1px solid ${bad ? FAIL : 'var(--border)'}`, color: bad ? FAIL : 'var(--text)' }}>{s.name}: {s.status}</span>
              })}
            </div>
          </div>
          {!ut
            ? <div className="card">No UT failure detected: none of the configured stage messages ({(cfg?.stages || []).map(s => `${s.stage}: "${s.message}"`).join(', ') || 'none'}) was found.</div>
            : (
              <div className="card">
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 8 }}>
                  <span style={{ fontWeight: 700, color: ut.result === 'passed' ? PASS : FAIL }}>{ut.result === 'passed' ? '✔ UTs passed' : ut.result === 'failed' ? `✖ ${ut.label}` : `${ut.label} (UT log result unknown)`}</span>
                  <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>stage {ut.stage}: {ut.message}</span>
                  <span style={{ flex: 1 }} />
                  {ut.log_url && <a href={ut.log_url} target="_blank" rel="noreferrer">UT log ↗</a>}
                  {ut.result === 'failed' && <button className="btn btn-primary btn-sm" disabled={job?.status === 'running'} onClick={fix}>🤖 Fix with AI</button>}
                </div>
                {ut.summary && <div className="mono" style={{ color: FAIL, marginBottom: 6 }}>{ut.summary}</div>}
                {(ut.results || ut.errors) && <pre style={{ margin: 0, padding: 8, background: 'var(--surface2)', borderRadius: 6, fontSize: 12, maxHeight: 360, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{ut.results || ut.errors}</pre>}
                {ut.result === 'passed' && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>BUILD SUCCESS found in the UT build log.</div>}
              </div>
            )}
          {job && (
            <div className="card" style={{ marginTop: 12 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                <b>AI fix</b> <span style={{ color: job.status === 'done' ? PASS : job.status === 'running' ? '#ff9800' : FAIL }}>{job.status}</span>
                <span style={{ flex: 1 }} />
                {job.status === 'running' && <button className="btn btn-sm" onClick={abort}>■ Abort</button>}
                {job.status === 'done' && !job.pushed && <button className="btn btn-sm btn-primary" onClick={push} title="git add, commit '<ticket>: UTs fixed' and push">⬆ Commit &amp; push</button>}
              </div>
              {job.msg && <div style={{ fontSize: 12, marginBottom: 6 }}>{job.msg}</div>}
              <pre ref={pre} style={{ margin: 0, padding: 8, background: 'var(--surface2)', borderRadius: 6, fontSize: 11, maxHeight: 320, overflow: 'auto', whiteSpace: 'pre-wrap' }}>{job.output}</pre>
            </div>
          )}
        </>
      )}
    </div>
  )
}
