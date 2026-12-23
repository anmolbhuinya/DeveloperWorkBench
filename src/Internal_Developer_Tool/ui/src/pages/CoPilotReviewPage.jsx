import { useState, useRef, useEffect } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'

const API = '/api/tools/copilot-review'

function parsePrUrl(raw) {
  try {
    const m = raw.trim().match(/github\.com\/([^/]+)\/([^/]+)\/pull\/(\d+)/)
    if (m) return { owner: m[1], repo: m[2], pr: m[3] }
  } catch {}
  return null
}

const SEV_RE = /\*\*(critical|high|medium|low|warning|error|note|suggestion)\*\*/i

function severityFromBody(body) {
  const m = body.match(SEV_RE)
  return m ? m[1].toUpperCase() : null
}

const SEV_COLOR = {
  CRITICAL:   { bg: '#B71C1C', color: '#fff' },
  HIGH:       { bg: '#C62828', color: '#fff' },
  ERROR:      { bg: '#C62828', color: '#fff' },
  MEDIUM:     { bg: '#E65100', color: '#fff' },
  WARNING:    { bg: '#F57F17', color: '#fff' },
  LOW:        { bg: '#2E7D32', color: '#fff' },
  NOTE:       { bg: '#546E7A', color: '#fff' },
  SUGGESTION: { bg: '#1565C0', color: '#fff' },
}

function SevBadge({ body }) {
  const sev = severityFromBody(body)
  if (!sev) return null
  const s = SEV_COLOR[sev] || { bg: '#546E7A', color: '#fff' }
  return (
    <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10,
      background: s.bg, color: s.color, marginRight: 6, flexShrink: 0 }}>
      {sev}
    </span>
  )
}

function CommentBody({ body }) {
  const parts = body.split(/```([\s\S]*?)```/)
  return (
    <div style={{ fontSize: 13, lineHeight: 1.6, color: 'var(--text)' }}>
      {parts.map((p, i) =>
        i % 2 === 1
          ? <pre key={i} style={{ background: 'var(--surface)', border: '1px solid var(--border)',
              borderRadius: 4, padding: '8px 10px', fontSize: 12, overflowX: 'auto',
              margin: '6px 0', fontFamily: 'monospace', whiteSpace: 'pre-wrap' }}>{p.trim()}</pre>
          : <span key={i}>{p}</span>
      )}
    </div>
  )
}

// ── Rich Copilot Review Body renderer ─────────────────────────────────────────

function SevChip({ level }) {
  const conf = {
    Critical: { bg: '#6A0000' }, High: { bg: '#B71C1C' },
    Medium:   { bg: '#BF360C' }, Low:  { bg: '#1B5E20' },
  }[level] || { bg: '#37474F' }
  return (
    <span style={{ display: 'inline-block', fontSize: 10, fontWeight: 700,
      padding: '1px 7px', borderRadius: 8, background: conf.bg, color: '#fff',
      verticalAlign: 'middle', whiteSpace: 'nowrap', margin: '0 2px' }}>{level}</span>
  )
}

function renderInline(text) {
  const parts = []
  let rem = String(text), k = 0
  while (rem.length > 0) {
    const cands = [
      { type: 'sev',      re: /\[\[SEV:([^\]]+)\]\]/              },
      { type: 'code',     re: /`([^`\n]+)`/                       },
      { type: 'bold',     re: /\*\*([^*\n]+)\*\*/                 },
      { type: 'mdlink',   re: /\[([^\]\n]+)\]\(([^)\n]+)\)/       },
      { type: 'htmllink', re: /<a\s[^>]*href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/ },
    ].map(c => { const mm = rem.match(c.re); return mm ? { type: c.type, match: mm, start: mm.index } : null })
     .filter(Boolean).sort((a, b) => a.start - b.start)
    if (!cands.length) { parts.push(<span key={k++}>{rem}</span>); break }
    const { type, match, start } = cands[0]
    if (start > 0) parts.push(<span key={k++}>{rem.slice(0, start)}</span>)
    if (type === 'sev') {
      parts.push(<SevChip key={k++} level={match[1]} />)
    } else if (type === 'code') {
      parts.push(<code key={k++} style={{ fontSize: 11, background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 3, padding: '1px 4px', fontFamily: 'monospace' }}>{match[1]}</code>)
    } else if (type === 'bold') {
      parts.push(<strong key={k++}>{match[1]}</strong>)
    } else if (type === 'mdlink') {
      const isAnchor = match[2].startsWith('#')
      parts.push(<a key={k++} href={isAnchor ? undefined : match[2]}
        target={isAnchor ? undefined : '_blank'} rel="noreferrer"
        style={{ color: 'var(--primary)', textDecoration: isAnchor ? 'none' : 'underline', cursor: isAnchor ? 'default' : 'pointer' }}>{match[1]}</a>)
    } else if (type === 'htmllink') {
      parts.push(<a key={k++} href={match[1]} target="_blank" rel="noreferrer"
        style={{ color: 'var(--primary)', textDecoration: 'underline' }}>{match[2].replace(/<[^>]+>/g, '')}</a>)
    }
    rem = rem.slice(start + match[0].length)
  }
  return parts
}

function processBodyLines(lines) {
  const out = []
  let listItems = [], tableRows = []

  function flushList() {
    if (!listItems.length) return
    out.push(
      <ul key={`l${out.length}`} style={{ margin: '3px 0 6px', padding: 0, listStyle: 'none' }}>
        {listItems.map((item, j) => (
          <li key={j} style={{ display: 'flex', alignItems: 'flex-start', gap: 7, marginBottom: 3, fontSize: 12, lineHeight: 1.5 }}>
            <span style={{ color: 'var(--text-muted)', flexShrink: 0, marginTop: 1 }}>•</span>
            <span style={{ flex: 1 }}>{renderInline(item)}</span>
          </li>
        ))}
      </ul>
    )
    listItems = []
  }

  function flushTable() {
    if (!tableRows.length) return
    const rows = tableRows.filter(r => !r.every(c => /^[-:\s]+$/.test(c)))
    if (rows.length) out.push(
      <div key={`t${out.length}`} style={{ overflowX: 'auto', margin: '6px 0' }}>
        <table style={{ borderCollapse: 'collapse', fontSize: 11, width: '100%' }}>
          <thead>
            <tr>{rows[0].map((c, j) => (
              <th key={j} style={{ padding: '4px 8px', textAlign: 'left', borderBottom: '1px solid var(--border)', color: 'var(--text-muted)', fontWeight: 600 }}>{renderInline(c.trim())}</th>
            ))}</tr>
          </thead>
          <tbody>
            {rows.slice(1).map((row, ri) => (
              <tr key={ri} style={{ borderBottom: '1px solid var(--border)' }}>
                {row.map((c, j) => <td key={j} style={{ padding: '4px 8px', verticalAlign: 'top' }}>{renderInline(c.trim())}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
    tableRows = []
  }

  for (let i = 0; i < lines.length; i++) {
    const t = lines[i].trim()

    if (t.startsWith('|') && t.endsWith('|')) {
      flushList()
      tableRows.push(t.slice(1, -1).split('|'))
      continue
    } else flushTable()

    // Skip the always-redundant top-level heading
    if (/^##\s+Copilot review overview/i.test(t)) continue

    const h2 = t.match(/^##\s+(.+)/)
    if (h2) { flushList(); out.push(<div key={`h2${i}`} style={{ fontSize: 13, fontWeight: 700, color: 'var(--text)', margin: '8px 0 3px' }}>{renderInline(h2[1])}</div>); continue }
    const h3 = t.match(/^###\s+(.+)/)
    if (h3) { flushList(); out.push(<div key={`h3${i}`} style={{ fontSize: 12, fontWeight: 700, color: 'var(--text)', margin: '6px 0 2px' }}>{renderInline(h3[1])}</div>); continue }
    if (t === '---') { flushList(); out.push(<hr key={`hr${i}`} style={{ border: 'none', borderTop: '1px solid var(--border)', margin: '8px 0' }} />); continue }

    if (t.startsWith('- ')) { listItems.push(t.slice(2)); continue }
    else flushList()

    if (t.startsWith('💡')) {
      out.push(<div key={`tip${i}`} style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 6 }}>💡 {renderInline(t.slice(1).trim())}</div>)
      continue
    }

    if (t === '') { out.push(<div key={`sp${i}`} style={{ height: 3 }} />); continue }

    out.push(<div key={`ln${i}`} style={{ fontSize: 12, lineHeight: 1.6, color: 'var(--text)' }}>{renderInline(t)}</div>)
  }
  flushList(); flushTable()
  return out
}

function DetailsBlock({ summaryHtml, content, defaultOpen }) {
  const [open, setOpen] = useState(!!defaultOpen)
  const summaryText = summaryHtml.replace(/<strong>(.*?)<\/strong>/gi, '$1').replace(/<[^>]+>/g, '').trim()
  return (
    <div style={{ marginTop: 6 }}>
      <button onClick={() => setOpen(o => !o)}
        style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 0',
          background: 'none', border: 'none', cursor: 'pointer', textAlign: 'left', width: '100%' }}>
        <span style={{ fontSize: 10, color: 'var(--text-muted)', flexShrink: 0 }}>{open ? '▾' : '▸'}</span>
        <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--primary)' }}>{summaryText}</span>
      </button>
      {open && (
        <div style={{ paddingLeft: 12, marginTop: 2, borderLeft: '2px solid var(--border)' }}>
          {processBodyLines(content.split('\n'))}
        </div>
      )}
    </div>
  )
}

function CopilotReviewBody({ body }) {
  if (!body) return null
  let src = body.replace(/<!--[\s\S]*?-->/g, '').trim()
  src = src.replace(/<picture>[\s\S]*?<\/picture>/gi, mp => {
    const lm = (mp.match(/alt="([^"]+)"/i)?.[1] || '').match(/(Critical|High|Medium|Low)/i)
    return lm ? `[[SEV:${lm[1]}]]` : ''
  })
  const segments = []
  const re = /<details([^>]*)>([\s\S]*?)<\/details>/gi
  let last = 0, dm
  while ((dm = re.exec(src)) !== null) {
    if (dm.index > last) segments.push({ type: 'text', content: src.slice(last, dm.index) })
    const sumM = dm[2].match(/<summary>([\s\S]*?)<\/summary>/)
    segments.push({ type: 'details', defaultOpen: /\bopen\b/i.test(dm[1]),
      summaryHtml: sumM ? sumM[1] : '',
      content: (sumM ? dm[2].slice(sumM.index + sumM[0].length) : dm[2]).trim() })
    last = dm.index + dm[0].length
  }
  if (last < src.length) segments.push({ type: 'text', content: src.slice(last) })
  return (
    <div style={{ fontSize: 12 }}>
      {segments.map((seg, idx) =>
        seg.type === 'details'
          ? <DetailsBlock key={idx} summaryHtml={seg.summaryHtml} content={seg.content} defaultOpen={seg.defaultOpen} />
          : <div key={idx}>{processBodyLines(seg.content.split('\n'))}</div>
      )}
    </div>
  )
}

// One Copilot inline comment. Resolved ones are green; unresolved ones amber. People's replies are one toggle away and back.
function CopilotComment({ c, i }) {
  const [view, setView] = useState('copilot')
  const replies = c.replies || []
  const tone = c.resolved ? { bar: '#2E7D32', bg: 'rgba(46,125,50,0.10)' } : { bar: '#E65100', bg: i % 2 === 0 ? 'var(--bg)' : 'var(--surface)' }
  return (
    <div style={{ padding: '12px 16px', borderTop: '1px solid var(--border)', borderLeft: `4px solid ${tone.bar}`, background: tone.bg }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, color: '#fff', background: c.resolved ? '#2E7D32' : '#E65100' }}>{c.resolved ? '✓ Resolved' : 'Unresolved'}</span>
        <SevBadge body={c.body} />
        {c.author && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>🤖 {c.author.replace(/\[bot\]$/, '')}</span>}
        {c.line && <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'monospace' }}>Line {c.line}</span>}
        {replies.length > 0 && (
          <button onClick={() => setView(v => v === 'copilot' ? 'replies' : 'copilot')}
            style={{ fontSize: 11, padding: '2px 10px', borderRadius: 10, cursor: 'pointer', border: '1px solid var(--primary,#1976d2)', background: view === 'replies' ? 'var(--primary,#1976d2)' : 'var(--bg)', color: view === 'replies' ? '#fff' : 'var(--primary,#1976d2)' }}>
            {view === 'replies' ? '← Back to Copilot comment' : `💬 ${replies.length} repl${replies.length === 1 ? 'y' : 'ies'}`}
          </button>)}
        {c.url && <a href={c.url} target="_blank" rel="noreferrer" style={{ fontSize: 11, color: 'var(--primary)', marginLeft: 'auto' }}>View on GitHub ↗</a>}
      </div>
      {view === 'copilot' ? <CommentBody body={c.body} /> : replies.map(r => (
        <div key={r.id} style={{ marginBottom: 8, paddingLeft: 10, borderLeft: '2px solid var(--border)' }}>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 2 }}>👤 {r.author}{r.created ? ` · ${r.created.slice(0, 10)}` : ''}</div>
          <CommentBody body={r.body} />
        </div>))}
    </div>
  )
}

function FileSection({ file }) {
  const unresolved = file.comments.filter(c => !c.resolved).length
  const allResolved = file.comments.length > 0 && unresolved === 0
  const [open, setOpen] = useState(!allResolved)   // fully resolved files start collapsed
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, marginBottom: 12, overflow: 'hidden' }}>
      <button
        onClick={() => setOpen(o => !o)}
        style={{ width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '10px 14px',
          background: 'var(--surface)', border: 'none', cursor: 'pointer', textAlign: 'left' }}>
        <span style={{ fontSize: 12 }}>{open ? '▾' : '▸'}</span>
        <span style={{ fontFamily: 'monospace', fontSize: 12, fontWeight: 600,
          color: 'var(--text)', flex: 1, wordBreak: 'break-all' }}>{file.path}</span>
        {allResolved ? (
          <span style={{ fontSize: 11, fontWeight: 700, color: '#2E7D32', flexShrink: 0 }}>
            ✓ Resolved · {file.comments.length} comment{file.comments.length !== 1 ? 's' : ''}
          </span>
        ) : (
          <span style={{ fontSize: 11, color: 'var(--text-muted)', flexShrink: 0 }}>
            <b style={{ color: '#E65100' }}>{unresolved} unresolved</b>
            {unresolved !== file.comments.length && ` · ${file.comments.length - unresolved} resolved`}
          </span>
        )}
      </button>
      {open && (
        <div>
          {file.comments.map((c, i) => <CopilotComment key={c.id ?? i} c={c} i={i} />)}
        </div>
      )}
    </div>
  )
}

// ── Files changed: diffs, viewed checkboxes, line comments and the review actions (comment / approve / request changes) ──
function parsePatch(patch) {
  const rows = []
  let o = 0, n = 0
  for (const line of (patch || '').split('\n')) {
    const h = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)/)
    if (h) { o = +h[1]; n = +h[2]; rows.push({ t: 'hunk', text: line }); continue }
    if (line.startsWith('\\')) continue
    if (line.startsWith('+')) rows.push({ t: 'add', n: n++, text: line.slice(1) })
    else if (line.startsWith('-')) rows.push({ t: 'del', o: o++, text: line.slice(1) })
    else rows.push({ t: 'ctx', o: o++, n: n++, text: line.slice(1) })
  }
  return rows
}
// Clearly visible in light and dark themes: strong tinted rows, a coloured edge and a bold +/- sign
const DIFF_BG = { add: 'rgba(46,160,67,0.35)', del: 'rgba(248,81,73,0.38)', hunk: 'rgba(56,139,253,0.25)', ctx: 'transparent' }
const DIFF_EDGE = { add: '#2ea043', del: '#f85149', hunk: '#388bfd', ctx: 'transparent' }

function DiffFile({ f, viewed, onView, post, remove, comments, me }) {
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState(null)       // row index being commented
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [menu, setMenu] = useState(null)   // right-click menu: { x, y, row, comment }
  useEffect(() => { if (!menu) return; const c = () => setMenu(null); window.addEventListener('click', c); window.addEventListener('scroll', c, true); return () => { window.removeEventListener('click', c); window.removeEventListener('scroll', c, true) } }, [menu])
  const rows = open ? parsePatch(f.patch) : []
  const send = async r => {
    setBusy(true); setMsg('')
    const e = await post(f.path, r.t === 'del' ? r.o : r.n, r.t === 'del' ? 'LEFT' : 'RIGHT', text)
    setBusy(false)
    if (e) setMsg(e); else { setText(''); setAt(null); setMsg('') }
  }
  const onLine = (r, i) => c => c.side === 'LEFT' ? r.t === 'del' && r.o === c.line : r.t !== 'del' && r.t !== 'hunk' && r.n === c.line
  const ctx = (e, i, r, comment) => { e.preventDefault(); e.stopPropagation(); setMenu({ x: e.clientX, y: e.clientY, i, comment }) }
  const num = { width: 44, textAlign: 'right', padding: '0 6px', color: 'var(--text-muted)', userSelect: 'none', verticalAlign: 'top' }
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 8, marginBottom: 10, overflow: 'hidden' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', background: 'var(--surface)' }}>
        <button onClick={() => setOpen(o => !o)} style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 12, color: 'var(--text)' }}>{open ? '▾' : '▸'}</button>
        <span onClick={() => setOpen(o => !o)} style={{ fontFamily: 'monospace', fontSize: 12, fontWeight: 600, flex: 1, wordBreak: 'break-all', cursor: 'pointer' }}>{f.path}</span>
        <span style={{ fontSize: 11, color: '#2E7D32', fontWeight: 600 }}>+{f.additions}</span>
        <span style={{ fontSize: 11, color: '#C62828', fontWeight: 600 }}>-{f.deletions}</span>
        <span style={{ fontSize: 10, color: 'var(--text-muted)', textTransform: 'uppercase' }}>{f.status}</span>
        <label style={{ fontSize: 11, display: 'flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}><input type="checkbox" checked={viewed} onChange={onView} /> Viewed</label>
      </div>
      {open && (f.patch ? (
        <div style={{ overflowX: 'auto', fontFamily: 'monospace', fontSize: 12 }}>
          <table style={{ borderCollapse: 'collapse', width: '100%' }}>
            <tbody>
              {rows.map((r, i) => [
                <tr key={i} style={{ background: DIFF_BG[r.t], boxShadow: `inset 4px 0 0 ${DIFF_EDGE[r.t]}`, fontWeight: r.t === 'hunk' ? 600 : 400 }} onContextMenu={e => r.t !== 'hunk' && ctx(e, i, r, null)}>
                  <td style={num}>{r.t === 'add' ? '' : r.o ?? ''}</td>
                  <td style={num}>{r.t === 'del' ? '' : r.n ?? ''}</td>
                  <td style={{ whiteSpace: 'pre', padding: '0 8px', color: r.t === 'hunk' ? '#58a6ff' : 'var(--text)' }}><b style={{ color: DIFF_EDGE[r.t], marginRight: 4 }}>{r.t === 'add' ? '+' : r.t === 'del' ? '−' : r.t === 'ctx' ? ' ' : ''}</b>{r.text}</td>
                </tr>,
                ...comments.filter(onLine(r, i)).map(c => (
                  <tr key={'k' + c.id}><td colSpan={3} onContextMenu={e => ctx(e, i, r, c)} style={{ padding: '6px 10px', background: 'var(--bg)', fontFamily: 'inherit', borderLeft: '3px solid #1976d2' }}>
                    <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 2 }}>💬 {c.author}{c.author === me ? ' (you)' : ''}{c.url && <> · <a href={c.url} target="_blank" rel="noreferrer" style={{ color: 'var(--primary)' }}>GitHub ↗</a></>}</div>
                    <div style={{ fontSize: 12, whiteSpace: 'pre-wrap', color: 'var(--text)' }}>{c.body}</div>
                  </td></tr>
                )),
                at === i && (
                  <tr key={'c' + i}><td colSpan={3} style={{ padding: 8, background: 'var(--bg)', fontFamily: 'inherit' }}>
                    <textarea value={text} onChange={e => setText(e.target.value)} rows={3} placeholder="Leave a comment on this line…" style={{ width: '100%', boxSizing: 'border-box', fontSize: 12, padding: 6, border: '1px solid var(--border)', borderRadius: 4, background: 'var(--surface)', color: 'var(--text)' }} />
                    <div style={{ display: 'flex', gap: 8, marginTop: 4, alignItems: 'center' }}>
                      <button disabled={busy || !text.trim()} onClick={() => send(r)} style={{ fontSize: 12, padding: '4px 12px', border: 'none', borderRadius: 4, background: 'var(--primary,#1976d2)', color: '#fff', cursor: 'pointer' }}>{busy ? 'Posting…' : 'Add comment'}</button>
                      <button onClick={() => setAt(null)} style={{ fontSize: 12, padding: '4px 12px', border: '1px solid var(--border)', borderRadius: 4, background: 'none', color: 'var(--text)', cursor: 'pointer' }}>Cancel</button>
                      {msg && <span style={{ fontSize: 12, color: '#B71C1C' }}>{msg}</span>}
                    </div>
                  </td></tr>
                ),
              ])}
            </tbody>
          </table>
          {msg && at === null && <div style={{ fontSize: 12, color: '#B71C1C', padding: '4px 10px' }}>⚠ {msg}</div>}
          {menu && (
            <div onClick={e => e.stopPropagation()} style={{ position: 'fixed', left: menu.x, top: menu.y, zIndex: 1000, background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 6, boxShadow: '0 4px 14px rgba(0,0,0,0.25)', fontFamily: 'sans-serif', minWidth: 160 }}>
              {!menu.comment && <div onClick={() => { setAt(menu.i); setMsg(''); setMenu(null) }} style={{ padding: '7px 14px', fontSize: 12, cursor: 'pointer' }}>💬 Add comment</div>}
              {menu.comment && menu.comment.author === me && (
                <div onClick={async () => { const c = menu.comment; setMenu(null); const e = await remove(c.id); if (e) setMsg(e) }} style={{ padding: '7px 14px', fontSize: 12, cursor: 'pointer', color: '#C62828' }}>🗑 Delete comment</div>)}
              {menu.comment && menu.comment.author !== me && <div style={{ padding: '7px 14px', fontSize: 12, color: 'var(--text-muted)' }}>Only your own comments can be deleted</div>}
            </div>)}
        </div>
      ) : <div style={{ padding: 10, fontSize: 12, color: 'var(--text-muted)' }}>No text diff available (binary, renamed or too large) — open it on GitHub.</div>)}
    </div>
  )
}

function FilesPanel({ owner, repo, pr, onSubmitted, onBack }) {
  const [data, setData] = useState(null)
  const [err, setErr] = useState('')
  const [filter, setFilter] = useState('')
  const vkey = `dwb_pr_viewed:${owner}/${repo}#${pr}`
  const [viewed, setViewed] = useState(() => { try { return JSON.parse(localStorage.getItem(vkey) || '{}') } catch { return {} } })
  const [body, setBody] = useState('')
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState(null)
  useEffect(() => {
    setData(null); setErr('')
    fetch(`${API}/files`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner, repo, pr }) })
      .then(r => r.json()).then(d => { if (d.ok) setData(d); else setErr(d.error || 'Failed to load files') }).catch(e => setErr(String(e)))
  }, [owner, repo, pr])
  const toggle = p => setViewed(v => { const n = { ...v, [p]: !v[p] }; localStorage.setItem(vkey, JSON.stringify(n)); return n })
  const post = async (path, line, side, text) => {
    try {
      const d = await fetch(`${API}/comment`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner, repo, pr, path, line, side, body: text, commit_id: data.head_sha }) }).then(r => r.json())
      if (d.ok && d.comment) setData(x => ({ ...x, comments: [...(x.comments || []), d.comment] }))
      return d.ok ? '' : (d.error || 'Failed')
    } catch (e) { return String(e) }
  }
  const remove = async id => {
    try {
      const d = await fetch(`${API}/comment/delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner, repo, pr, id }) }).then(r => r.json())
      if (d.ok) setData(x => ({ ...x, comments: (x.comments || []).filter(c => c.id !== id) }))
      return d.ok ? '' : (d.error || 'Failed')
    } catch (e) { return String(e) }
  }
  const submit = async event => {
    setBusy(event); setNote(null)
    try {
      const d = await fetch(`${API}/submit`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner, repo, pr, event, body }) }).then(r => r.json())
      if (d.ok) {
        setNote({ ok: true, text: 'Review submitted' }); setBody(''); onSubmitted && onSubmitted()
        if (event !== 'COMMENT') setData(x => ({ ...x, my_state: event === 'APPROVE' ? 'APPROVED' : 'CHANGES_REQUESTED' }))
      } else setNote({ ok: false, text: d.error || 'Failed' })
    } catch (e) { setNote({ ok: false, text: String(e) }) }
    setBusy('')
  }
  if (err) return <div style={{ padding: '12px 16px', background: '#FFEBEE', border: '1px solid #EF9A9A', borderRadius: 8, fontSize: 13, color: '#B71C1C' }}>⚠ {err}</div>
  if (!data) return <div style={{ padding: 24, textAlign: 'center' }}><span className="spinner" /></div>
  const files = data.files.filter(f => !filter || f.path.toLowerCase().includes(filter.toLowerCase()))
  const done = data.files.filter(f => viewed[f.path]).length
  const rb = (bg, c) => ({ fontSize: 12, fontWeight: 600, padding: '6px 14px', border: bg ? 'none' : '1px solid var(--border)', borderRadius: 6, background: bg || 'var(--bg)', color: c || 'var(--text)', cursor: 'pointer' })
  const approved = data.my_state === 'APPROVED', changes = data.my_state === 'CHANGES_REQUESTED'
  // The same review bar is shown above and below the file list; the Approve / Request changes buttons reflect the review already submitted
  const bar = (
    <div className="card" style={{ marginBottom: 12 }}>
      <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>Submit your review</div>
      <textarea value={body} onChange={e => setBody(e.target.value)} rows={3} placeholder="Review comment (required for Comment / Request changes)…" style={{ width: '100%', boxSizing: 'border-box', fontSize: 12, padding: 6, border: '1px solid var(--border)', borderRadius: 4, background: 'var(--bg)', color: 'var(--text)' }} />
      <div style={{ display: 'flex', gap: 8, marginTop: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <button disabled={!!busy} onClick={() => submit('COMMENT')} style={rb()}>{busy === 'COMMENT' ? 'Submitting…' : '💬 Comment'}</button>
        <button disabled={!!busy || approved} onClick={() => submit('APPROVE')} style={{ ...rb(approved ? '#1b5e20' : '#2e7d32', '#fff'), cursor: approved ? 'default' : 'pointer' }}>{busy === 'APPROVE' ? 'Submitting…' : approved ? '✓ Approved' : '✓ Approve'}</button>
        <button disabled={!!busy || changes} onClick={() => submit('REQUEST_CHANGES')} style={{ ...rb(changes ? '#8e0000' : '#c62828', '#fff'), cursor: changes ? 'default' : 'pointer' }}>{busy === 'REQUEST_CHANGES' ? 'Submitting…' : changes ? '✕ Changes requested' : '✕ Request changes'}</button>
        {onBack && <button onClick={onBack} style={{ ...rb('#1565c0', '#fff'), marginLeft: 'auto' }}>← Back to PR Review Panel</button>}
        {note && <span style={{ fontSize: 12, color: note.ok ? '#2E7D32' : '#B71C1C' }}>{note.ok ? '✓ ' : '⚠ '}{note.text}</span>}
      </div>
    </div>
  )
  return (
    <div>
      <details className="card" style={{ marginBottom: 12 }} open>
        <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: 13 }}>📝 PR Description <span style={{ fontWeight: 400, color: 'var(--text-muted)', fontSize: 12 }}>— {data.pr_title}{data.pr_author ? ` · by ${data.pr_author}` : ''}</span></summary>
        <div style={{ marginTop: 8, maxHeight: 320, overflow: 'auto' }}>
          {data.pr_body && data.pr_body.trim()
            ? <CopilotReviewBody body={data.pr_body} />
            : <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No description provided.</div>}
        </div>
      </details>
      {bar}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 10 }}>
        <div style={{ fontWeight: 700, fontSize: 14 }}>{data.files.length} file{data.files.length !== 1 ? 's' : ''} changed <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--text-muted)' }}>· {done} viewed</span></div>
        <input value={filter} onChange={e => setFilter(e.target.value)} placeholder="Filter by file path…" style={{ width: 260, fontSize: 12, fontFamily: 'monospace', padding: '6px 8px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg)', color: 'var(--text)' }} />
      </div>
      {files.map(f => <DiffFile key={f.path} f={f} viewed={!!viewed[f.path]} onView={() => toggle(f.path)} post={post} remove={remove} me={data.me} comments={(data.comments || []).filter(c => c.path === f.path)} />)}
      {bar}
    </div>
  )
}

// ── Security Analyzer: scans the lines the PR adds for risky patterns ──
const SEC_COLOR = { Critical: '#6a0000', High: '#c62828', Medium: '#e65100', Low: '#546e7a' }
function SecurityPanel({ owner, repo, pr }) {
  const [rep, setRep] = useState(null)
  const [busy, setBusy] = useState(false)
  const run = () => {
    setBusy(true); setRep(null)
    fetch(`${API}/security`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner, repo, pr }) })
      .then(r => r.json()).then(setRep).catch(e => setRep({ ok: false, error: String(e) })).finally(() => setBusy(false))
  }
  useEffect(() => { run() }, [owner, repo, pr])
  const th = { textAlign: 'left', padding: '4px 8px', fontSize: 11, background: 'var(--surface)', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }
  const td = { padding: '4px 8px', fontSize: 12, borderBottom: '1px solid var(--border)', verticalAlign: 'top' }
  const counts = rep?.ok ? ['Critical', 'High', 'Medium', 'Low'].map(s => [s, rep.findings.filter(f => f.severity === s).length]) : []
  return (
    <div className="card">
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <div style={{ fontWeight: 700, fontSize: 14, flex: 1 }}>🛡 Security Analyzer</div>
        <button onClick={run} disabled={busy} style={{ fontSize: 12, padding: '4px 12px', border: '1px solid var(--border)', borderRadius: 4, background: 'var(--bg)', color: 'var(--text)', cursor: 'pointer' }}>{busy ? 'Scanning…' : 'Re-scan'}</button>
      </div>
      {busy && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}><span className="spinner" style={{ width: 12, height: 12, borderWidth: 2 }} /> Scanning the lines added by this PR …</div>}
      {rep && !rep.ok && <div style={{ fontSize: 12, color: '#B71C1C' }}>⚠ {rep.error}</div>}
      {rep?.ok && (
        <>
          <div style={{ display: 'flex', gap: 8, marginBottom: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{rep.scanned} file(s) scanned · {rep.findings.length} finding(s)</span>
            {counts.filter(([, n]) => n).map(([s, n]) => <span key={s} style={{ background: SEC_COLOR[s], color: '#fff', borderRadius: 10, padding: '1px 9px', fontSize: 11, fontWeight: 600 }}>{s} {n}</span>)}
          </div>
          {rep.findings.length === 0
            ? <div style={{ fontSize: 13, color: '#2E7D32' }}>✓ No risky patterns found in the added lines. (Pattern scan only — it does not replace a full security review.)</div>
            : (
              <div style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                  <thead><tr><th style={th}>Severity</th><th style={th}>Finding</th><th style={th}>File</th><th style={th}>Line</th><th style={th}>Code</th></tr></thead>
                  <tbody>{rep.findings.map((f, i) => (
                    <tr key={i}>
                      <td style={td}><span style={{ background: SEC_COLOR[f.severity], color: '#fff', borderRadius: 10, padding: '1px 9px', fontSize: 11, fontWeight: 600 }}>{f.severity}</span></td>
                      <td style={td}>{f.rule}</td>
                      <td style={{ ...td, fontFamily: 'monospace', wordBreak: 'break-all' }}>{f.path}</td>
                      <td style={td}>{f.line || ''}</td>
                      <td style={{ ...td, fontFamily: 'monospace', wordBreak: 'break-all' }}>{f.code}</td>
                    </tr>))}</tbody>
                </table>
              </div>)}
        </>
      )}
    </div>
  )
}

export default function CoPilotReviewPage() {
  const [searchParams]            = useSearchParams()
  const [tab, setTab]             = useState('copilot')   // copilot | files
  // Review time tracking (opened from Sprint > PR Reviews): counts visible seconds, saved to the sprint's "PR Reviews" sheet
  const track = searchParams.get('track') === '1' ? { pr: searchParams.get('prUrl') || '', sprint: searchParams.get('sprint') || '', jira: searchParams.get('jira') || '' } : null
  const secRef = useRef(0)
  const [elapsed, setElapsed] = useState(0)
  const [saved, setSaved] = useState('')
  const trackRef = useRef(track); trackRef.current = track
  const saveTime = () => {
    const t = trackRef.current, s = secRef.current
    if (!t || !t.pr || !t.sprint || s < 1) return inflight.current
    secRef.current = 0
    inflight.current = inflight.current.then(() => fetch('/api/project-management/sprint/pr-review-time', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file: t.sprint, pr: t.pr, jira_id: t.jira, seconds: s }) }))
      .then(r => r.json()).then(d => { if (d.ok) setSaved(d.time); else { secRef.current += s } }).catch(() => { secRef.current += s })
    return inflight.current
  }
  const inflight = useRef(Promise.resolve())
  const navigate = useNavigate()
  // Back to Sprint > PR Reviews: finish saving the review time, then open that tab and sync it with GitHub
  const backToPanel = async () => {
    await saveTime()
    navigate('/project-management/sprint', { state: { openSprint: { file: track.sprint, name: track.sprint.replace(/\.xlsx$/i, ''), _openTab: 'PR Reviews', _autoSync: true } } })
  }
  // The timer runs only while this page is open and its browser tab is visible; it autosaves every 15 s and adds to the stored total
  useEffect(() => {
    if (!track) return
    fetch(`/api/project-management/sprint/pr-review-time?file=${encodeURIComponent(track.sprint)}`).then(r => r.json()).then(d => { if (d.ok && d.times && d.times[track.pr]) setSaved(d.times[track.pr]) }).catch(() => {})
    let n = 0
    const id = setInterval(() => {
      if (document.hidden) return
      secRef.current += 1; setElapsed(e => e + 1)
      if (++n % 15 === 0) saveTime()
    }, 1000)
    const onHide = () => { if (document.hidden) saveTime() }
    window.addEventListener('pagehide', saveTime)
    document.addEventListener('visibilitychange', onHide)
    return () => { clearInterval(id); window.removeEventListener('pagehide', saveTime); document.removeEventListener('visibilitychange', onHide); saveTime() }
  }, [])
  const autoRan                   = useRef(false)
  const [urlInput, setUrlInput]   = useState('')
  const [owner,    setOwner]      = useState('')
  const [repo,     setRepo]       = useState('')
  const [pr,       setPr]         = useState('')
  const [loading,  setLoading]    = useState(false)
  const [result,   setResult]     = useState(null)
  const [error,    setError]      = useState(null)
  const [fileFilter, setFileFilter] = useState('')
  const [deps, setDeps]         = useState(null)    // dependency changes of the PR (right-hand panel)
  const [depsLoading, setDepsLoading] = useState(false)
  const [tests, setTests] = useState(null)
  const [testsLoading, setTestsLoading] = useState(false)
  const [depTab, setDepTab] = useState('all')   // all = overall issues, pr = issues caused by this PR
  const [prrCfg, setPrrCfg] = useState({ baseline_project: '', dependency_analyzer: true, test_case_analyzer: true, jqassistant_apps: [] })
  useEffect(() => { fetch('/api/tools/ai-pr-review/config').then(r => r.json()).then(d => { if (d.ok) setPrrCfg(d) }).catch(() => {}) }, [])
  const savePrr = async patch => {
    const r = await fetch('/api/tools/ai-pr-review/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) }).then(r => r.json())
    if (r.ok) setPrrCfg(r)
  }

  const exportDeps = async fmt => {
    const res = await fetch(`${API}/dependencies/export`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ format: fmt, report: deps, scope: depTab }) })
    if (!res.ok) { alert('Export failed'); return }
    const blob = await res.blob()
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob)
    a.download = `dependency-report-${(deps.pr?.repo || 'repo').replace('/', '_')}-pr${deps.pr?.number || ''}${fmt === 'csv' && depTab === 'pr' ? '-pr-only' : ''}.${fmt}`
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }

  const exportTests = async fmt => {
    const res = await fetch(`${API}/tests/export`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ format: fmt, report: tests }) })
    if (!res.ok) { alert('Export failed'); return }
    const blob = await res.blob()
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob)
    a.download = `testcase-report-${(tests.pr?.repo || 'repo').replace('/', '_')}-pr${tests.pr?.number || ''}.${fmt}`
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }
  const loadTests = (o, r, p, force) => {
    setTests(null)
    if (!force && !prrCfg.test_case_analyzer) return
    setTestsLoading(true)
    fetch(`${API}/tests`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner: o, repo: r, pr: p }) })
      .then(x => x.json()).then(setTests).catch(e => setTests({ ok: false, error: String(e) }))
      .finally(() => setTestsLoading(false))
  }

  const loadDeps = (o, r, p) => { loadTests(o, r, p); loadDepsOnly(o, r, p) }
  const loadDepsOnly = (o, r, p, force) => {
    setDeps(null)
    if (!force && !prrCfg.dependency_analyzer) return
    setDepsLoading(true)
    fetch(`${API}/dependencies`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner: o, repo: r, pr: p }) })
      .then(x => x.json()).then(setDeps).catch(e => setDeps({ ok: false, error: String(e) }))
      .finally(() => setDepsLoading(false))
  }

  useEffect(() => {
    if (autoRan.current) return
    const raw = searchParams.get('prUrl')
    if (!raw) return
    const parsed = parsePrUrl(raw)
    if (!parsed) return
    autoRan.current = true
    setOwner(parsed.owner); setRepo(parsed.repo); setPr(parsed.pr)
    setError(null); setResult(null); setLoading(true)
    fetch(`${API}/fetch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ owner: parsed.owner, repo: parsed.repo, pr: parsed.pr }),
    })
      .then(r => r.json())
      .then(d => { if (d.ok) { setResult(d); loadDeps(parsed.owner, parsed.repo, parsed.pr) } else setError(d.error || 'Failed to fetch Copilot review') })
      .catch(e => setError(String(e)))
      .finally(() => setLoading(false))
  }, [searchParams])

  function applyUrl() {
    const p = parsePrUrl(urlInput)
    if (!p) { setError('Could not parse GitHub PR URL — paste the full URL (github.com/owner/repo/pull/123)'); return }
    setError(null)
    setOwner(p.owner); setRepo(p.repo); setPr(p.pr)
    setUrlInput('')
  }

  async function fetchReview() {
    if (!owner || !repo || !pr) { setError('Owner, repo and PR number are required'); return }
    setError(null); setResult(null); setLoading(true)
    try {
      const r = await fetch(`${API}/fetch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ owner, repo, pr }),
      })
      const d = await r.json()
      if (d.ok) { setResult(d); loadDeps(owner, repo, pr) }
      else      setError(d.error || 'Failed to fetch Copilot review')
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }

  const inputStyle = {
    width: '100%', fontSize: 13, padding: '8px 10px',
    border: '1px solid var(--border)', borderRadius: 6,
    background: 'var(--bg)', color: 'var(--text)',
    outline: 'none', boxSizing: 'border-box',
  }
  const labelStyle = {
    display: 'block', fontSize: 11, fontWeight: 600,
    color: 'var(--text-muted)', textTransform: 'uppercase',
    letterSpacing: '0.05em', marginBottom: 5,
  }

  const filteredFiles = result?.files?.filter(f =>
    !fileFilter || f.path.toLowerCase().includes(fileFilter.toLowerCase())
  ) ?? []

  return (
    <div style={{ padding: '24px 28px' }}>
      {/* Header */}
      <div style={{ marginBottom: 20, display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, margin: 0, color: 'var(--text)' }}>
            AI PR Review
          </h1>
          <div style={{ fontSize: 13, color: 'var(--text-muted)', marginTop: 4 }}>
            View GitHub Copilot review comments for a Pull Request
          </div>
        </div>
        {searchParams.get('back') && (
          <button className="btn btn-sm" style={{ alignSelf: 'flex-start' }} onClick={() => navigate(searchParams.get('back'), { state: { openStage: searchParams.get('backStage') || undefined } })}>
            ← Back{searchParams.get('backLabel') ? ` to ${searchParams.get('backLabel')}` : ''}
          </button>)}
        {track && (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 10, padding: '6px 12px', border: '1px solid #ef6c00', borderRadius: 8, fontSize: 13, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <span style={{ color: '#ef6c00', fontWeight: 700 }}>⏱ Review time {String(Math.floor(elapsed / 3600))}:{String(Math.floor(elapsed / 60) % 60).padStart(2, '0')}:{String(elapsed % 60).padStart(2, '0')}</span>
            <button onClick={saveTime} style={{ fontSize: 12, padding: '3px 10px', border: '1px solid var(--border)', borderRadius: 4, background: 'var(--bg)', color: 'var(--text)', cursor: 'pointer' }}>Save time</button>
            <button onClick={backToPanel} style={{ fontSize: 12, padding: '3px 10px', border: 'none', borderRadius: 4, background: '#1565c0', color: '#fff', cursor: 'pointer', fontWeight: 600 }}>← Back to PR Review Panel</button>
            <span title="Saved to the sprint PR Reviews sheet automatically, when you leave this page or press Save time" style={{ fontSize: 11, color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>{saved ? `Total saved for this PR: ${saved} (h:mm)` : 'Autosaves to the sprint PR Reviews sheet'}</span>
          </div>
        )}
      </div>

    <div>
    <div>

      {/* Paste PR URL and Parameters side by side */}
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 2fr) minmax(0, 3fr)', gap: 16, alignItems: 'stretch' }}>
      {/* URL shortcut */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 10 }}>
          Paste PR URL <span style={{ fontWeight: 400, color: 'var(--text-muted)', fontSize: 12 }}>(optional shortcut)</span>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input
            value={urlInput}
            onChange={e => setUrlInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && applyUrl()}
            placeholder="https://github.com/owner/repo/pull/123"
            style={{ ...inputStyle, flex: 1, fontSize: 12, fontFamily: 'monospace' }}
          />
          <button onClick={applyUrl}
            style={{ padding: '8px 16px', fontSize: 13, fontWeight: 600,
              background: 'var(--primary,#1976d2)', color: '#fff',
              border: 'none', borderRadius: 6, cursor: 'pointer', whiteSpace: 'nowrap' }}>
            Apply
          </button>
        </div>
      </div>

      {/* Params */}
      <div className="card" style={{ marginBottom: 16, height: 'auto' }}>
        <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 16 }}>Parameters</div>
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(110px,1fr) minmax(110px,1fr) 100px auto', gap: 12, alignItems: 'end' }}>
          <div>
            <label style={labelStyle}>Owner</label>
            <input value={owner} onChange={e => setOwner(e.target.value)} placeholder="HealthEdge"
              style={inputStyle}
              onFocus={e => e.target.style.borderColor = 'var(--primary,#1976d2)'}
              onBlur={e  => e.target.style.borderColor = 'var(--border)'} />
          </div>
          <div>
            <label style={labelStyle}>Repository</label>
            <input value={repo} onChange={e => setRepo(e.target.value)} placeholder="payor"
              style={inputStyle}
              onFocus={e => e.target.style.borderColor = 'var(--primary,#1976d2)'}
              onBlur={e  => e.target.style.borderColor = 'var(--border)'} />
          </div>
          <div>
            <label style={labelStyle}>Pull Request #</label>
            <input value={pr} onChange={e => setPr(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && fetchReview()}
              placeholder="1234" style={inputStyle}
              onFocus={e => e.target.style.borderColor = 'var(--primary,#1976d2)'}
              onBlur={e  => e.target.style.borderColor = 'var(--border)'} />
          </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button onClick={fetchReview} disabled={loading}
            style={{ padding: '9px 24px', fontSize: 13, fontWeight: 700,
              background: loading ? 'var(--surface)' : 'var(--primary,#1976d2)',
              color: loading ? 'var(--text-muted)' : '#fff',
              border: 'none', borderRadius: 6, cursor: loading ? 'not-allowed' : 'pointer',
              display: 'flex', alignItems: 'center', gap: 8 }}>
            {loading && <span className="spinner" style={{ width: 13, height: 13, borderWidth: 2 }} />}
            {loading ? 'Fetching…' : '🔍  Fetch Copilot Review'}
          </button>
          {!loading && (owner || repo || pr) && (
            <button onClick={() => { setOwner(''); setRepo(''); setPr(''); setResult(null); setError(null) }}
              style={{ fontSize: 12, padding: '6px 12px', background: 'none',
                border: '1px solid var(--border)', borderRadius: 6, cursor: 'pointer',
                color: 'var(--text-muted)' }}>
              Clear
            </button>
          )}
        </div>
        </div>
      </div>
      </div>

      {/* Error */}
      {error && (
        <div style={{ padding: '12px 16px', background: '#FFEBEE', border: '1px solid #EF9A9A',
          borderRadius: 8, fontSize: 13, color: '#B71C1C', marginBottom: 16 }}>
          ⚠ {error}
        </div>
      )}

      {/* Result */}
      {result && (
        <>
          {/* PR header */}
          <div className="card" style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 16, flexWrap: 'wrap' }}>
              <div style={{ flex: 1 }}>
                <a href={result.pr.url} target="_blank" rel="noreferrer"
                  style={{ fontSize: 15, fontWeight: 700, color: 'var(--primary)', textDecoration: 'none' }}>
                  #{result.pr.number} — {result.pr.title}
                </a>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
                  {owner}/{repo} · by {result.pr.author} · {result.pr.state}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 10, flexShrink: 0 }}>
                <div style={{ textAlign: 'center' }}>
                  <div style={{ fontSize: 22, fontWeight: 700, color: 'var(--primary)' }}>
                    {result.total_comments}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>inline comments</div>
                  {result.resolved_comments > 0 && <div style={{ fontSize: 11, color: '#2E7D32', fontWeight: 600 }}>✓ {result.resolved_comments} resolved</div>}
                </div>
                <div style={{ textAlign: 'center' }}>
                  <div style={{ fontSize: 22, fontWeight: 700, color: 'var(--primary)' }}>
                    {result.total_reviews}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>reviews</div>
                </div>
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 6, marginBottom: 14 }}>
            {[['copilot', '🤖 Copilot Review'], ['files', '📄 Manual Review'], ['deps', '📦 Dependency Analyzer'], ['tests', '🧪 Test Case Analyzer'], ['security', '🛡 Security Analyzer']].map(([k, l]) => (
              <button key={k} onClick={() => setTab(k)} style={{ fontSize: 13, padding: '6px 16px', borderRadius: 6, cursor: 'pointer', fontWeight: 600,
                border: '1px solid var(--primary,#1976d2)', background: tab === k ? 'var(--primary,#1976d2)' : 'var(--bg)', color: tab === k ? '#fff' : 'var(--primary,#1976d2)' }}>{l}</button>
            ))}
          </div>
          {tab === 'files' && <FilesPanel owner={owner} repo={repo} pr={pr} onBack={track && track.sprint ? backToPanel : null} />}
          {tab === 'copilot' && <>
          {/* No Copilot activity */}
          {result.total_comments === 0 && result.total_reviews === 0 && (
            <div style={{ padding: '20px 16px', textAlign: 'center', color: 'var(--text-muted)',
              fontSize: 13, background: 'var(--surface)', borderRadius: 8, marginBottom: 16 }}>
              No GitHub Copilot review activity found on this PR.
            </div>
          )}

          {/* Review summaries */}
          {result.review_summaries?.length > 0 && (
            <div style={{ marginBottom: 16 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
                <span style={{ fontSize: 18 }}>🤖</span>
                <div style={{ fontWeight: 700, fontSize: 15, color: 'var(--text)' }}>Copilot Review Summary</div>
                <span style={{ fontSize: 12, color: 'var(--text-muted)', background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 10, padding: '1px 8px' }}>
                  {result.review_summaries.length} review{result.review_summaries.length !== 1 ? 's' : ''}
                </span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {result.review_summaries.map(r => {
                  const stateKey = r.state || 'COMMENTED'
                  const stateConf = {
                    APPROVED:           { icon: '✅', label: 'Approved',          bg: 'rgba(46,125,50,0.08)',  border: '#4CAF50', badge: '#2E7D32' },
                    CHANGES_REQUESTED:  { icon: '🔴', label: 'Changes Requested', bg: 'rgba(183,28,28,0.07)', border: '#EF5350', badge: '#B71C1C' },
                    DISMISSED:          { icon: '⬜', label: 'Dismissed',         bg: 'var(--surface)',        border: '#90A4AE', badge: '#546E7A' },
                    COMMENTED:          { icon: '💬', label: 'Commented',         bg: 'var(--surface)',        border: '#78909C', badge: '#455A64' },
                  }[stateKey] || { icon: '💬', label: stateKey, bg: 'var(--surface)', border: '#78909C', badge: '#546E7A' }
                  return (
                    <div key={r.id} style={{
                      border: `1px solid var(--border)`,
                      borderLeft: `4px solid ${stateConf.border}`,
                      borderRadius: 8,
                      background: stateConf.bg,
                      overflow: 'hidden',
                    }}>
                      {/* Review header */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '10px 16px', borderBottom: r.body ? '1px solid var(--border)' : 'none' }}>
                        <span style={{ fontSize: 16, lineHeight: 1 }}>{stateConf.icon}</span>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                          <span style={{ fontSize: 12, fontWeight: 700, color: stateConf.badge }}>{stateConf.label}</span>
                          <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>GitHub Copilot</span>
                        </div>
                        {r.url && (
                          <a href={r.url} target="_blank" rel="noreferrer"
                            style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--primary)', display: 'flex', alignItems: 'center', gap: 4, textDecoration: 'none', padding: '3px 10px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg)' }}>
                            View on GitHub <span style={{ fontSize: 10 }}>↗</span>
                          </a>
                        )}
                      </div>
                      {/* Review body */}
                      {r.body && (
                        <div style={{ padding: '12px 16px' }}>
                          <CopilotReviewBody body={r.body} />
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
          )}

          {/* Inline comments by file */}
          {result.files?.length > 0 && (
            <>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
                <div style={{ fontWeight: 700, fontSize: 14 }}>
                  Inline Comments · {result.files.length} file{result.files.length !== 1 ? 's' : ''}
                </div>
                <input
                  value={fileFilter}
                  onChange={e => setFileFilter(e.target.value)}
                  placeholder="Filter by file path…"
                  style={{ ...inputStyle, width: 260, fontSize: 12, fontFamily: 'monospace' }}
                />
              </div>
              {filteredFiles.map(f => <FileSection key={f.path} file={f} />)}
              {filteredFiles.length === 0 && (
                <div style={{ fontSize: 13, color: 'var(--text-muted)', padding: '12px 0' }}>
                  No files match "{fileFilter}"
                </div>
              )}
            </>
          )}
          </>}
        </>
      )}

    {/* Dependency Analyzer tab: checkbox and baseline project at the top right of the header, the report below (settings live in Tools\AI_PR_Review_Tool\config.xlsx) */}
    {result && tab === 'deps' && (
      <div className="card" style={{ marginBottom: 16, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <div style={{ fontWeight: 700, fontSize: 14, flex: 1 }}>📦 Dependency Analyzer</div>
        <label style={{ fontSize: 13, fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
          <input type="checkbox" checked={prrCfg.dependency_analyzer} onChange={async e => { const on = e.target.checked; await savePrr({ dependency_analyzer: on ? 'on' : 'off' }); if (on) loadDepsOnly(owner, repo, pr, true); else setDeps(null) }} />
          Dependency analyzer
        </label>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>Baseline project</span>
        <input list="prr-apps" value={prrCfg.baseline_project} onChange={e => setPrrCfg(c => ({ ...c, baseline_project: e.target.value }))}
          onBlur={e => savePrr({ baseline_project: e.target.value })} style={{ ...{ fontSize: 13, padding: '5px 8px', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--bg)', color: 'var(--text)' }, width: 200 }} />
        <datalist id="prr-apps">{prrCfg.jqassistant_apps.map(a => <option key={a} value={a} />)}</datalist>
        <span style={{ fontSize: 11, color: 'var(--text-muted)', flexBasis: '100%', textAlign: 'right' }}>A jQAssistant code base (analyzed). PR dependency versions are compared with it.</span>
      </div>
    )}
    {result && tab === 'tests' && (
      <div className="card" style={{ marginBottom: 16, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <div style={{ fontWeight: 700, fontSize: 14, flex: 1 }}>🧪 Test Case Analyzer</div>
        <label style={{ fontSize: 13, fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
          <input type="checkbox" checked={prrCfg.test_case_analyzer} onChange={async e => { const on = e.target.checked; await savePrr({ test_case_analyzer: on ? 'on' : 'off' }); if (on) loadTests(owner, repo, pr, true); else setTests(null) }} />
          Test case analyzer
        </label>
      </div>
    )}
    {result && tab === 'security' && <SecurityPanel owner={owner} repo={repo} pr={pr} />}


    {tab === 'deps' && (result || depsLoading) && prrCfg.dependency_analyzer && (
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          <div style={{ fontWeight: 700, fontSize: 14, flex: 1 }}>📦 Dependency report</div>
          {deps?.ok && ['json', 'html', 'csv', 'xlsx'].map(f => (
            <button key={f} onClick={() => exportDeps(f)} style={{ fontSize: 11, padding: '3px 9px', border: '1px solid var(--border)', borderRadius: 4, background: 'var(--bg)', color: 'var(--text)', cursor: 'pointer' }}>{f.toUpperCase()}</button>
          ))}
        </div>
        {depsLoading && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}><span className="spinner" style={{ width: 12, height: 12, borderWidth: 2 }} /> Resolving dependencies across the repository …</div>}
        {deps && !deps.ok && <div style={{ fontSize: 12, color: '#B71C1C' }}>⚠ {deps.error}</div>}
        {deps?.ok && deps.note && <div style={{ fontSize: 11, color: '#E65100', marginBottom: 8 }}>{deps.note}</div>}
        {deps?.ok && deps.baseline && (
          <div style={{ fontSize: 11, marginBottom: 8, color: deps.totals?.baseline_mismatch ? '#B71C1C' : 'var(--text-muted)', fontWeight: deps.totals?.baseline_mismatch ? 700 : 400 }}>
            Baseline: {deps.baseline.project || '—'}{deps.baseline.available ? ` · ${deps.totals?.baseline_mismatch || 0} version mismatch${deps.totals?.baseline_mismatch === 1 ? '' : 'es'} with the baseline` : ' · not analyzed'}
          </div>
        )}
        {deps?.ok && (
          <div style={{ display: 'flex', gap: 6, marginBottom: 10 }}>
            {[['all', 'Overall issues'], ['pr', 'Caused by this PR']].map(([t, l]) => (
              <button key={t} onClick={() => setDepTab(t)} style={{ fontSize: 12, padding: '4px 12px', borderRadius: 4, cursor: 'pointer', fontWeight: 600,
                border: '1px solid var(--primary)', background: depTab === t ? 'var(--primary)' : 'var(--bg)', color: depTab === t ? '#fff' : 'var(--primary)' }}>{l}</button>
            ))}
          </div>
        )}
        {deps?.ok && (() => {
          const rows = (deps.placeholders || []).filter(p => depTab === 'all' || p.pr)
          const th = { textAlign: 'left', padding: '3px 6px', fontSize: 10, background: 'var(--surface)', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }
          const td = { padding: '3px 6px', fontSize: 11, borderBottom: '1px solid var(--border)', wordBreak: 'break-all' }
          return (
            <div style={{ marginBottom: 12 }}>
              <div style={{ fontWeight: 700, fontSize: 12, color: '#455A64', borderBottom: '2px solid #455A64', paddingBottom: 2, marginBottom: 4 }}>Placeholders ({rows.length})</div>
              {rows.length === 0 ? <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>None</div> : (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead><tr><th style={th}>Placeholder</th><th style={th}>Used by</th><th style={th}>Value</th><th style={th}>Base version</th><th style={th}>Defined in</th><th style={th}>Line</th></tr></thead>
                    <tbody>{rows.map((p, i) => (
                      <tr key={i} style={p.mismatch ? { background: '#FFEBEE', color: '#B71C1C', fontWeight: 600 } : undefined}><td style={{ ...td, fontFamily: 'monospace' }}>${'{'}{p.key}{'}'}</td><td style={td}>{p.used_by}</td><td style={td}>{p.value}{p.mismatch ? ' ⚠' : ''}</td><td style={td}>{p.base_value}</td><td style={{ ...td, fontFamily: 'monospace' }}>{p.file}</td><td style={td}>{p.line}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
            </div>
          )
        })()}
        {deps?.ok && [
          ['added',      'New Dependencies Added',   '#2E7D32'],
          ['removed',    'Dependencies Removed',     '#C62828'],
          ['updated',    'Dependencies Updated',     '#E65100'],
          ['dup_module', 'Duplicate Dependencies — same module', '#6A1B9A'],
          ['dup_repo',   'Duplicate Dependencies — version mismatch in repository', '#00695C'],
        ].map(([k, title, color]) => {
          const rows = (deps[k] || []).filter(e => depTab === 'all' || e.pr || k === 'added' || k === 'removed' || k === 'updated')
          const th = { textAlign: 'left', padding: '3px 6px', fontSize: 10, background: 'var(--surface)', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }
          const td = { padding: '3px 6px', fontSize: 11, borderBottom: '1px solid var(--border)', wordBreak: 'break-all' }
          return (
            <div key={k} style={{ marginBottom: 12 }}>
              <div style={{ fontWeight: 700, fontSize: 12, color, borderBottom: `2px solid ${color}`, paddingBottom: 2, marginBottom: 4 }}>{title} ({rows.length})</div>
              {rows.length === 0 ? <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>None</div> : (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead><tr>
                      <th style={th}>Module</th><th style={th}>Group</th><th style={th}>Artifact</th>
                      {k === 'updated' ? <><th style={th}>Version (from → to)</th><th style={th}>Scope</th></> : <><th style={th}>Version</th><th style={th}>Scope</th></>}
                      <th style={th}>Placeholder</th>
                      {(k === 'added' || k === 'updated') && <th style={th}>Baseline</th>}
                      {(k === 'dup_module' || k === 'dup_repo') && <th style={th}>Line</th>}
                      {k === 'dup_repo' && <th style={th}>File</th>}
                    </tr></thead>
                    <tbody>{rows.map((e, i) => [
                      k === 'dup_module' && (i === 0 || rows[i - 1].module !== e.module || rows[i - 1].group !== e.group || rows[i - 1].artifact !== e.artifact) && (
                        <tr key={'g' + i}><td colSpan={7} style={{ ...td, background: 'rgba(106,27,154,0.08)', fontWeight: 700, color: '#6A1B9A' }}>
                          {e.module} — {e.group}:{e.artifact} <span style={{ fontWeight: 400 }}>({rows.filter(r => r.module === e.module && r.group === e.group && r.artifact === e.artifact).length} declarations in {e.file})</span>
                        </td></tr>
                      ),
                      <tr key={i} title={e.file} style={e.baseline_status === 'MISMATCH' ? { background: '#FFEBEE', color: '#B71C1C', fontWeight: 600 } : undefined}>
                        <td style={td}>{e.module}</td><td style={td}>{e.group}</td><td style={td}>{e.artifact}</td>
                        {k === 'updated'
                          ? <><td style={td}>{e.from_version} → <b>{e.to_version}</b></td><td style={td}>{e.from_scope === e.to_scope ? e.to_scope : `${e.from_scope} → ${e.to_scope}`}</td></>
                          : <><td style={td}>{e.version}</td><td style={td}>{e.scope}</td></>}
                        <td style={{ ...td, fontFamily: 'monospace' }}>{e.placeholder}</td>
                        {(k === 'added' || k === 'updated') && <td style={td}>{e.baseline_status === 'MISMATCH' ? `⚠ baseline ${e.baseline_versions}` : (e.baseline_status || '')}</td>}
                        {(k === 'dup_module' || k === 'dup_repo') && <td style={td}>{e.line}</td>}
                        {k === 'dup_repo' && <td style={{ ...td, fontFamily: 'monospace' }}>{e.file}</td>}
                      </tr>
                    ])}</tbody>
                  </table>
                </div>
              )}
            </div>
          )
        })}
      </div>
    )}

    {tab === 'tests' && (result || testsLoading) && prrCfg.test_case_analyzer && (
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          <div style={{ fontWeight: 700, fontSize: 14, flex: 1 }}>🧪 Test case analyzer</div>
          {tests?.ok && ['json', 'html', 'csv', 'xlsx'].map(f => (
            <button key={f} onClick={() => exportTests(f)} style={{ fontSize: 11, padding: '3px 9px', border: '1px solid var(--border)', borderRadius: 4, background: 'var(--bg)', color: 'var(--text)', cursor: 'pointer' }}>{f.toUpperCase()}</button>
          ))}
        </div>
        {testsLoading && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}><span className="spinner" style={{ width: 12, height: 12, borderWidth: 2 }} /> Analyzing test cases …</div>}
        {tests && !tests.ok && <div style={{ fontSize: 12, color: '#B71C1C' }}>⚠ {tests.error}</div>}
        {tests?.ok && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 8 }}>{tests.totals.test_files} test file(s) changed</div>}
        {tests?.ok && [['added', 'New Test Cases Added', '#2E7D32'], ['deleted', 'Test Cases Deleted', '#C62828'], ['modified', 'Test Cases Modified', '#E65100']].map(([k, title, color]) => {
          const rows = tests[k] || []
          const th = { textAlign: 'left', padding: '3px 6px', fontSize: 10, background: 'var(--surface)', borderBottom: '1px solid var(--border)', whiteSpace: 'nowrap' }
          const td = { padding: '3px 6px', fontSize: 11, borderBottom: '1px solid var(--border)', wordBreak: 'break-all' }
          return (
            <div key={k} style={{ marginBottom: 12 }}>
              <div style={{ fontWeight: 700, fontSize: 12, color, borderBottom: `2px solid ${color}`, paddingBottom: 2, marginBottom: 4 }}>{title} ({rows.length})</div>
              {rows.length === 0 ? <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>None</div> : (
                <div style={{ overflowX: 'auto' }}>
                  <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                    <thead><tr><th style={th}>Test case</th><th style={th}>Class</th><th style={th}>Module</th><th style={th}>Line</th><th style={th}>File</th></tr></thead>
                    <tbody>{rows.map((e, i) => (
                      <tr key={i}><td style={td}>{e.test}</td><td style={td}>{e.class}</td><td style={td}>{e.module}</td><td style={td}>{k === 'modified' && e.old_line !== e.line ? `${e.old_line} → ${e.line}` : e.line}</td><td style={{ ...td, fontFamily: 'monospace' }}>{e.file}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
            </div>
          )
        })}
      </div>
    )}
    </div>
    </div>
    </div>
  )
}
