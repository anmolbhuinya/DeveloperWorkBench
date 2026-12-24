// INTEG_TEST_GROUP checklist for a test group category. Every group starts checked;
// unchecked ones are remembered per category in integSettings.excluded.
export function selectedIntegGroups(groups, excluded) {
  return (groups || []).filter(g => !(excluded || []).includes(g))
}

// Test Group Category is multi-select: integSettings.categories (falls back to the old single `category`)
export function selectedCats(options, s) {
  if (Array.isArray(s?.categories)) return (options || []).filter(c => s.categories.includes(c))   // may be empty (all deselected)
  const ok = (options || []).filter(c => c === s?.category)
  return ok.length ? ok : ((options || []).length ? [options[0]] : [])
}
// groups to send: union of the checked groups of every selected category (a flat '*' list when the job has no categories)
export function integUnion(options, s, groupsByCat) {
  const cats = (options || []).length === 0 ? ['*'] : selectedCats(options, s)
  const all = [], picked = []
  cats.forEach(c => { selectedIntegGroups(groupsByCat[c] || [], (s?.excluded || {})[c]).forEach(g => { if (!picked.includes(g)) picked.push(g) }); (groupsByCat[c] || []).forEach(g => { if (!all.includes(g)) all.push(g) }) })
  return { cats, all, picked }
}
export function CategoryMultiSelect({ options, selected, onChange }) {
  const toggle = c => onChange(selected.includes(c) ? selected.filter(x => x !== c) : [...selected, c])
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px', alignItems: 'center', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--surface)', padding: '6px 8px' }}>
      <span style={{ display: 'flex', gap: 8, fontSize: 11 }}>
        <a href="#all" onClick={e => { e.preventDefault(); onChange([...options]) }}>Select all</a>
        <a href="#none" onClick={e => { e.preventDefault(); onChange([]) }}>Deselect all</a>
      </span>
      {options.map(c => <label key={c} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, cursor: 'pointer' }}><input type="checkbox" checked={selected.includes(c)} onChange={() => toggle(c)} />{c}</label>)}
    </div>)
}

export default function IntegGroupPicker({ groups, excluded, onChange, disabled }) {
  const ex = excluded || []
  const all = groups || []
  const toggle = g => onChange(ex.includes(g) ? ex.filter(x => x !== g) : [...ex, g])
  const checkedCount = all.filter(g => !ex.includes(g)).length

  return (
    <div className="form-group" style={{ marginBottom: 10, opacity: disabled ? 0.5 : 1 }}>
      <label className="field-label" style={{ fontSize: 11, display: 'flex', alignItems: 'center', gap: 8 }}>
        <span>INTEG_TEST_GROUP <span style={{ color: 'var(--text-muted)', fontWeight: 400 }}>({checkedCount}/{all.length} selected)</span></span>
        {all.length > 0 && !disabled && (
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
            <a href="#all" onClick={e => { e.preventDefault(); onChange([]) }} style={{ fontSize: 11 }}>All</a>
            <a href="#none" onClick={e => { e.preventDefault(); onChange([...all]) }} style={{ fontSize: 11 }}>None</a>
          </span>
        )}
      </label>
      {all.length === 0 ? (
        <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>No groups configured for this category.</div>
      ) : (
        <div style={{ maxHeight: 160, overflow: 'auto', border: '1px solid var(--border)', borderRadius: 6, background: 'var(--surface)', padding: '4px 8px' }}>
          {all.map(g => (
            <label key={g} title={g} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, fontFamily: 'monospace', padding: '2px 0', cursor: disabled ? 'default' : 'pointer' }}>
              <input type="checkbox" checked={!ex.includes(g)} disabled={disabled} onChange={() => toggle(g)} />
              <span style={{ wordBreak: 'break-all' }}>{g}</span>
            </label>
          ))}
        </div>
      )}
      {disabled && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 4 }}>Custom Test Groups below override the category.</div>}
    </div>
  )
}
