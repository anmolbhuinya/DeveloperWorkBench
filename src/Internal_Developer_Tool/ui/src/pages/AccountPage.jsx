import { useState, useEffect } from 'react'

export default function AccountPage() {
  const [email, setEmail] = useState(''), [msg, setMsg] = useState('')
  useEffect(() => { fetch('/api/account/email').then(r => r.json()).then(d => d.ok && setEmail(d.email || '')).catch(() => {}) }, [])
  const save = async () => {
    setMsg('')
    const d = await fetch('/api/account/email', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email }) }).then(r => r.json()).catch(() => ({ ok: false, error: 'Request failed' }))
    setMsg(d.ok ? 'Saved' : (d.error || 'Not saved'))
  }
  return (
    <div>
      <h1 className="page-title" style={{ marginBottom: 28 }}>Account</h1>
      <div className="card" style={{ maxWidth: 440 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 20, marginBottom: 24 }}>
          <div style={{
            width: 56, height: 56, borderRadius: '50%',
            background: 'var(--primary)', color: '#0d1117',
            fontSize: 22, fontWeight: 700,
            display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
          }}>A</div>
          <div>
            <div style={{ fontSize: 18, fontWeight: 700 }}>Anmol</div>
            <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>Developer</div>
          </div>
        </div>
        <div className="meta">
          <div className="meta-item">
            <div className="meta-label">Platform</div>
            <div className="meta-value">Developer WorkBench</div>
          </div>
          <div className="meta-item">
            <div className="meta-label">Role</div>
            <div className="meta-value">Developer</div>
          </div>
        </div>
        <div style={{ marginTop: 20 }}>
          <div className="meta-label" style={{ marginBottom: 4 }}>Email</div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input value={email} onChange={e => { setEmail(e.target.value); setMsg('') }} onKeyDown={e => e.key === 'Enter' && save()} placeholder="name@company.com" style={{ flex: 1, fontSize: 13, padding: '5px 8px' }} />
            <button className="btn btn-sm btn-primary" onClick={save}>Save</button>
          </div>
          {msg && <div style={{ fontSize: 12, marginTop: 4, color: msg === 'Saved' ? '#2e7d32' : '#c62828' }}>{msg}</div>}
        </div>
      </div>
    </div>
  )
}
