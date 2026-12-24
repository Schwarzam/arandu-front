import { type FormEvent, type KeyboardEvent as ReactKeyboardEvent, useEffect, useId, useMemo, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, Clock, Crosshair, Download, Search } from 'lucide-react'
import { api, formatDateTimeUtc, formatMjdDateTime, type SearchObject } from './shared'
import { parseQuery } from './search-query'

const RECENT_KEY = 'arandu-recent-searches'
const readRecent = (): string[] => { try { const value = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]'); return Array.isArray(value) ? value.filter(item => typeof item === 'string').slice(0, 5) : [] } catch { return [] } }
const saveRecent = (query: string) => { try { localStorage.setItem(RECENT_KEY, JSON.stringify([query, ...readRecent().filter(item => item !== query)].slice(0, 5))) } catch { /* Storage can be disabled. */ } }

const examples = [
  { value: 'last:25', title: 'Newest detections' },
  { value: '150.4357 1.9974 30', title: 'Position in degrees, radius in arcsec' },
  { value: "10:01:44.6 +01:59:50.7 1'", title: 'Sexagesimal position, 1 arcmin radius' },
  { value: '150.4357 1.9974 60 points:1', title: 'Position, more than 1 detection' },
  { value: 'classification:candidate_transient', title: 'Classification label' },
]

export const searchObjects = (query: string, limit: number, signal?: AbortSignal) => api<{ objects: SearchObject[]; description?: string }>('/api/search/discovery', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ query, limit }), signal })

export function SearchBox({ initialValue = '', loading = false, onSearch }: { initialValue?: string; loading?: boolean; onSearch: (query: string) => void }) {
  const [value, setValue] = useState(initialValue), [open, setOpen] = useState(false), [active, setActive] = useState(-1), [recent, setRecent] = useState(readRecent)
  const input = useRef<HTMLInputElement>(null), id = useId()
  const parsed = useMemo(() => parseQuery(value), [value])
  useEffect(() => { setValue(initialValue) }, [initialValue])
  useEffect(() => {
    const focusSearch = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (document.querySelector('[role="dialog"]') || target?.closest('input, textarea, select, [contenteditable]')) return
      if ((event.key === '/' && !event.ctrlKey && !event.metaKey) || (event.key.toLowerCase() === 'k' && (event.ctrlKey || event.metaKey))) { event.preventDefault(); input.current?.focus(); input.current?.select() }
    }
    window.addEventListener('keydown', focusSearch); return () => window.removeEventListener('keydown', focusSearch)
  }, [])
  const options = useMemo(() => {
    const needle = value.trim().toLowerCase()
    const all = [...recent.map(item => ({ value: item, title: 'Recent search', recent: true })), ...examples.filter(item => !recent.includes(item.value)).map(item => ({ ...item, recent: false }))]
    return all.filter(item => item.value !== value.trim() && (!needle || `${item.value} ${item.title}`.toLowerCase().includes(needle)))
  }, [recent, value])
  const run = (query: string) => {
    const text = query.trim()
    setValue(text); setActive(-1)
    if (!parseQuery(text)?.ok) return
    saveRecent(text); setRecent(readRecent()); setOpen(false); input.current?.blur(); onSearch(text)
  }
  const submit = (event: FormEvent) => { event.preventDefault(); run(open && options[active] ? options[active].value : value) }
  const onKeyDown = (event: ReactKeyboardEvent) => {
    if (event.key === 'Escape') { setOpen(false); setActive(-1); return }
    if ((event.key !== 'ArrowDown' && event.key !== 'ArrowUp') || !options.length) return
    event.preventDefault(); setOpen(true)
    setActive(index => event.key === 'ArrowDown' ? (index + 1) % options.length : (index <= 0 ? options.length : index) - 1)
  }
  const expanded = open && options.length > 0
  return <form className="search-box" role="search" onSubmit={submit}>
    <div className="search-field">
      <Search size={20} aria-hidden="true" />
      <input ref={input} aria-label="Search the catalogue" aria-describedby={`${id}-hint`} autoComplete="off" spellCheck={false} role="combobox" aria-expanded={expanded} aria-controls={`${id}-list`} aria-activedescendant={expanded && active >= 0 ? `${id}-${active}` : undefined} placeholder="Object ID, position, or label" value={value} onFocus={() => setOpen(true)} onBlur={() => { setOpen(false); setActive(-1) }} onChange={event => { setValue(event.target.value); setActive(-1); setOpen(true) }} onKeyDown={onKeyDown} />
      <kbd title="Press / to focus the search">/</kbd>
      <button disabled={loading}>{loading ? 'Searching…' : 'Search'}</button>
    </div>
    {expanded && <div className="search-options" id={`${id}-list`} role="listbox" aria-label="Suggested searches">{options.map((item, index) => <div role="option" id={`${id}-${index}`} aria-selected={index === active} key={item.value} onMouseDown={event => event.preventDefault()} onMouseEnter={() => setActive(index)} onClick={() => run(item.value)}>{item.recent ? <Clock size={15} /> : <Search size={15} />}<code>{item.value}</code><span>{item.title}</span></div>)}</div>}
    <p className={`search-hint ${parsed && !parsed.ok ? 'invalid' : ''}`} id={`${id}-hint`} aria-live="polite">{!parsed ? 'Paste an ID or coordinates in degrees or sexagesimal. The radius defaults to 10″.' : parsed.ok ? <><b>{parsed.kind}</b> {parsed.label}</> : parsed.error}</p>
  </form>
}

type SortKey = 'dia_object_id' | 'ra' | 'dec' | 'separation_arcsec' | 'n_dia_sources' | 'last_alert_mjd_tai' | 'last_published_at'
const columns: { key: SortKey; label: string }[] = [{ key: 'dia_object_id', label: 'Object ID' }, { key: 'ra', label: 'RA' }, { key: 'dec', label: 'Dec' }, { key: 'separation_arcsec', label: 'Separation' }, { key: 'n_dia_sources', label: 'Detections' }, { key: 'last_alert_mjd_tai', label: 'Last alert (UTC)' }, { key: 'last_published_at', label: 'Published (UTC)' }]

function compare(a: SearchObject, b: SearchObject, key: SortKey, direction: number) {
  const left = a[key], right = b[key]
  if (left == null || right == null) return left == null ? (right == null ? 0 : 1) : -1
  // IDs exceed the safe integer range, so compare them as digit strings.
  if (key === 'dia_object_id') return direction * (String(left).length - String(right).length || String(left).localeCompare(String(right)))
  return direction * (typeof left === 'string' ? left.localeCompare(String(right)) : left - Number(right))
}

function downloadCsv(objects: SearchObject[]) {
  const csv = [columns.map(column => column.key).join(','), ...objects.map(object => columns.map(column => object[column.key] ?? '').join(','))].join('\n')
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })), link = document.createElement('a')
  link.href = url; link.download = 'arandu-search.csv'; link.click(); URL.revokeObjectURL(url)
}

export default function DiscoverySearch({ query, onSearch, onOpenObject }: { query: string; onSearch: (query: string) => void; onOpenObject: (id: string) => void }) {
  const [results, setResults] = useState<SearchObject[] | null>(null), [description, setDescription] = useState(''), [error, setError] = useState(''), [loading, setLoading] = useState(false), [attempt, setAttempt] = useState(0)
  const [sort, setSort] = useState<{ key: SortKey; direction: 1 | -1 } | null>(null)
  useEffect(() => {
    setResults(null); setDescription(''); setError(''); setSort(null); setLoading(false)
    const parsed = parseQuery(query)
    if (!parsed) return
    if (!parsed.ok) { setError(parsed.error); return }
    const controller = new AbortController()
    setLoading(true)
    searchObjects(parsed.query, 100, controller.signal).then(result => {
      if (controller.signal.aborted) return
      setResults(result.objects); setDescription(result.description ?? '')
      if (parsed.kind === 'Object ID' && result.objects.length === 1) onOpenObject(result.objects[0].dia_object_id)
    }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not complete the search.') }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [query, attempt, onOpenObject])
  const sorted = useMemo(() => results && sort ? [...results].sort((a, b) => compare(a, b, sort.key, sort.direction)) : results ?? [], [results, sort])
  const submit = (next: string) => next === query ? setAttempt(value => value + 1) : onSearch(next)
  return <section className="page">
    <div className="page-heading"><div><h2>Object discovery</h2><p>Every search has its own link, so you can share the address of this page.</p></div></div>
    <SearchBox initialValue={query} loading={loading} onSearch={submit} />
    {error && <p className="error search-error" role="alert">{error}</p>}
    {loading && <div className="result-skeleton" role="status"><span className="sr-only">Searching…</span>{Array.from({ length: 6 }, (_, index) => <span className="skeleton" key={index} />)}</div>}
    {sorted.length > 0 && <>
      <div className="result-heading"><p><b>{sorted.length} {sorted.length === 1 ? 'object' : 'objects'}</b>{description && ` · ${description}`}{sorted.length === 100 && ' · showing the first 100'}</p><button className="share-object" onClick={() => downloadCsv(sorted)}><Download size={15} /> CSV</button></div>
      <div className="result-table-wrap"><table><thead><tr>{columns.map(column => { const selected = sort?.key === column.key; return <th key={column.key} aria-sort={selected ? (sort.direction === 1 ? 'ascending' : 'descending') : 'none'}><button onClick={() => setSort({ key: column.key, direction: selected && sort.direction === 1 ? -1 : 1 })}>{column.label}{selected && (sort.direction === 1 ? <ArrowUp size={13} /> : <ArrowDown size={13} />)}</button></th> })}</tr></thead>
        <tbody>{sorted.map(object => <tr key={object.dia_object_id} className="clickable-row" onClick={() => onOpenObject(object.dia_object_id)}><td><button className="object-link">{object.dia_object_id}</button></td><td>{Number(object.ra).toFixed(6)}°</td><td>{Number(object.dec).toFixed(6)}°</td><td>{object.separation_arcsec != null ? `${Number(object.separation_arcsec).toFixed(2)}″` : '—'}</td><td>{object.n_dia_sources ?? '—'}</td><td>{object.last_alert_mjd_tai != null ? <time title={`MJD ${Number(object.last_alert_mjd_tai).toFixed(5)}`}>{formatMjdDateTime(Number(object.last_alert_mjd_tai))}</time> : '—'}</td><td>{object.last_published_at ? <time>{formatDateTimeUtc(object.last_published_at)}</time> : '—'}</td></tr>)}</tbody></table></div>
    </>}
    {!loading && !error && sorted.length === 0 && <div className="empty-results"><Crosshair size={25} /><p>{results ? 'No objects match this search. Try a larger radius or a different label.' : 'Search by object ID, sky position, classification, or the newest observations.'}</p></div>}
  </section>
}
