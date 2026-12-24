import { type FormEvent, useState } from 'react'
import { BANDS, buildQuery, CATALOGUES, type Filters, parseQuery } from './search-query'

const catalogueNames: Record<string, string> = { 'solar-system': 'Solar System object', gaia: 'Gaia', ned: 'NED', star: 'Reference star', galaxy: 'Reference galaxy' }
const DAY = /^\d{4}-\d{2}-\d{2}$/
const splitRange = (value = '') => { const [from, to] = value.includes('..') ? value.split('..') : DAY.test(value) ? [value, value] : ['', '']; return { from: DAY.test(from) ? from : '', to: DAY.test(to) ? to : '' } }
const joinRange = (from: string, to: string) => !from && !to ? '' : from === to ? from : `${from}..${to}`

/** A form over the same language as the search box, so either can edit the other. */
export default function FilterPanel({ query, onSearch }: { query: string; onSearch: (query: string) => void }) {
  const parsed = parseQuery(query)
  const [filters, setFilters] = useState<Filters>(parsed?.ok && !parsed.filters.id ? parsed.filters : {})
  const [position, setPosition] = useState(parsed?.ok && parsed.position ? `${Number(parsed.position.ra.toFixed(6))} ${Number(parsed.position.dec.toFixed(6))}` : '')
  const [radius, setRadius] = useState(parsed?.ok && parsed.position ? String(parsed.position.radius) : '10')
  const [error, setError] = useState('')
  const set = (key: string, value: string) => { setError(''); setFilters(current => ({ ...current, [key]: value })) }
  const bands = (filters.band ?? '').toUpperCase().split(',').filter(Boolean)
  const observed = splitRange(filters.date)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const next = buildQuery(filters, position.trim() && `${position.trim()} ${radius || 10}`), result = parseQuery(next)
    if (!result) setError('Fill in at least one filter.'); else if (!result.ok) setError(result.error); else onSearch(next)
  }
  return <form className="filter-panel" onSubmit={submit}>
    <label className="wide">Position<input value={position} onChange={event => { setError(''); setPosition(event.target.value) }} placeholder="RA Dec, degrees or sexagesimal" /></label>
    <label>Radius (arcsec)<input type="number" min="0.1" max="7200" step="any" value={radius} onChange={event => setRadius(event.target.value)} /></label>
    <label>Observed from (UTC)<input type="date" value={observed.from} max={observed.to || undefined} onChange={event => set('date', joinRange(event.target.value, observed.to))} /></label>
    <label>Observed until<input type="date" value={observed.to} min={observed.from || undefined} onChange={event => set('date', joinRange(observed.from, event.target.value))} /></label>
    <label>First detected since<input type="date" value={splitRange(filters.first).from} onChange={event => set('first', event.target.value && `${event.target.value}..`)} /></label>
    <label>Minimum S/N<input type="number" min="0" step="any" value={filters.snr ?? ''} onChange={event => set('snr', event.target.value)} /></label>
    <label>Minimum reliability<input type="number" min="0" max="1" step="0.01" value={filters.reliability ?? ''} onChange={event => set('reliability', event.target.value)} /></label>
    <label>More detections than<input type="number" min="0" step="1" value={filters.points ?? ''} onChange={event => set('points', event.target.value)} /></label>
    <label>Change from reference<select value={filters.change ?? ''} onChange={event => set('change', event.target.value)}><option value="">Any</option><option value="brighter">Brighter</option><option value="fainter">Fainter</option></select></label>
    {(['match', 'exclude'] as const).map(key => <label key={key}>{key === 'match' ? 'Has a match in' : 'Has no match in'}<select value={filters[key] ?? ''} onChange={event => set(key, event.target.value)}><option value="">Any</option>{filters[key]?.includes(',') && <option value={filters[key]}>{filters[key]}</option>}{CATALOGUES.map(item => <option key={item} value={item}>{catalogueNames[item]}</option>)}</select></label>)}
    <fieldset><legend>Bands</legend>{BANDS.map(band => <button type="button" key={band} aria-pressed={bands.includes(band)} onClick={() => set('band', (bands.includes(band) ? bands.filter(item => item !== band) : [...bands, band]).join(','))}>{band}</button>)}</fieldset>
    <div className="filter-actions">{error && <p role="alert">{error}</p>}<button type="button" onClick={() => { setFilters({}); setPosition(''); setRadius('10'); setError('') }}>Clear</button><button className="primary">Apply filters</button></div>
  </form>
}
