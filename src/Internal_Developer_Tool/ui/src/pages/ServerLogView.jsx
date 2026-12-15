import { useState, useRef } from 'react'
import ItLogView from './ItLogView'

// Server log viewer: the IT log panel (search, coloured lines, watched strings, export) for a live server log.
// Watched strings are remembered per server (storageKey).
const btn = (primary, disabled) => ({
  fontSize: 11, fontWeight: 600, padding: '3px 12px', borderRadius: 6, cursor: disabled ? 'not-allowed' : 'pointer',
  background: disabled ? 'var(--surface2)' : primary ? '#2E7D32' : 'rgba(25,118,210,0.08)',
  color: disabled ? 'var(--text-muted)' : primary ? '#fff' : '#1565C0',
  border: primary && !disabled ? 'none' : '1px solid var(--border)',
})

export default function ServerLogView({ text, storageKey, exportName = 'server-log', height = 480, running = true }) {
  const key = `dwb_log_watch:${storageKey}`
  const [watches, setWatches] = useState(() => { try { return JSON.parse(localStorage.getItem(key) || '[]') } catch { return [] } })
  const save = w => { setWatches(w); try { localStorage.setItem(key, JSON.stringify(w)) } catch { /* quota */ } }
  const termRef = useRef(null)
  return <ItLogView text={text} running={running} watches={watches} saveWatches={save} btn={btn} termRef={termRef} exportName={exportName} emptyText="Waiting for log output…" height={height} />
}
