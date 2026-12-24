import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, RefreshCw } from 'lucide-react'
import { api, FitsCutout, formatDateTimeUtc, formatMjdDateTime, parseUtc, type ObjectDetails, type SearchObject, type Source } from './shared'
import { SearchBox, searchObjects } from './search'

const FIELD_COUNT = 40
const CARD_COUNT = 6
const REFRESH_MS = 60_000

const mjdDay = (mjd: number) => new Date((Math.floor(mjd) - 40587) * 86_400_000).toISOString().slice(0, 10)
const relativeFormat = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
function relativeTime(date: Date) {
  const seconds = (date.getTime() - Date.now()) / 1000
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]] as const) if (Math.abs(seconds) >= size) return relativeFormat.format(Math.round(seconds / size), unit)
  return 'just now'
}

// Keep details across visits to the page; a new alert changes the key.
const detailCache = new Map<string, Promise<ObjectDetails>>()
function loadDetail(object: SearchObject) {
  const key = `${object.dia_object_id}:${object.last_alert_dia_source_id ?? ''}`
  let request = detailCache.get(key)
  if (!request) {
    request = api<ObjectDetails>(`/api/objects/${object.dia_object_id}`)
    request.catch(() => detailCache.delete(key))
    detailCache.set(key, request)
    if (detailCache.size > 60) detailCache.delete(detailCache.keys().next().value!)
  }
  return request
}

/** Plots the newest objects at their real offsets, with north up and east left. */
function SkyField({ objects, highlighted, onHighlight, onOpen }: { objects: SearchObject[]; highlighted: string | null; onHighlight: (id: string | null) => void; onOpen: (id: string) => void }) {
  const field = useMemo(() => {
    if (!objects.length) return null
    const origin = objects[0], cosDec = Math.max(Math.cos(Number(origin.dec) * Math.PI / 180), .01)
    const near = objects.map(object => ({ object, x: ((Number(object.ra) - Number(origin.ra) + 540) % 360 - 180) * cosDec * 60, y: (Number(object.dec) - Number(origin.dec)) * 60 })).filter(item => Math.hypot(item.x, item.y) <= 60)
    const xs = near.map(item => item.x), ys = near.map(item => item.y)
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2, cy = (Math.min(...ys) + Math.max(...ys)) / 2
    const reach = Math.max(...near.map(item => Math.hypot(item.x - cx, item.y - cy)), .2) * 1.1
    const scale = 170 / reach
    const bar = [.1, .2, .5, 1, 2, 5, 10, 20].filter(size => size * scale <= 110).at(-1) ?? .1
    return { bar, barWidth: bar * scale, points: near.map(({ object, x, y }) => ({ object, x: 200 - (x - cx) * scale, y: 200 - (y - cy) * scale })) }
  }, [objects])
  const selected = field?.points.find(point => point.object.dia_object_id === highlighted) ?? field?.points[0]
  return <figure className="sky-field">
    <svg viewBox="0 0 400 400" role="img" aria-label={field ? `Sky positions of the ${field.points.length} newest objects` : 'Loading sky positions'}>
      <g className="sky-grid"><circle cx="200" cy="200" r="190" /><circle cx="200" cy="200" r="127" /><circle cx="200" cy="200" r="63" /><path d="M200 10V390M10 200H390" /></g>
      <text x="207" y="26">N</text><text x="16" y="193">E</text>
      {field?.points.map((point, index) => {
        const id = point.object.dia_object_id, isSelected = point === selected
        return <g key={id} transform={`translate(${point.x} ${point.y})`} className={`sky-point ${isSelected ? 'selected' : ''}`} onMouseEnter={() => onHighlight(id)} onMouseLeave={() => onHighlight(null)} onClick={() => onOpen(id)}>
          <circle r="12" className="sky-hit" />{isSelected && <circle r="7" className="sky-pulse" />}
          <circle r={Math.min(3 + Math.sqrt(point.object.n_dia_sources ?? 1), 8)} className="sky-dot" style={{ animationDelay: `${index * 25}ms` }} />
        </g>
      })}
      {field && <g className="sky-scale" transform="translate(24 380)"><path d={`M0 -4V0H${field.barWidth}V-4`} /><text x="0" y="-10">{field.bar < 1 ? `${field.bar * 60}″` : `${field.bar}′`}</text></g>}
    </svg>
    <figcaption>{selected ? <><code>{selected.object.dia_object_id}</code><span>RA {Number(selected.object.ra).toFixed(4)}° · Dec {Number(selected.object.dec).toFixed(4)}°</span></> : <span>Waiting for alert positions</span>}</figcaption>
  </figure>
}

function Sparkline({ sources }: { sources: Source[] }) {
  const points = sources.filter(item => item.psf_flux != null && Number.isFinite(Number(item.psf_flux))).map(item => ({ x: Number(item.midpoint_mjd_tai), y: Number(item.psf_flux) }))
  if (points.length < 2) return <p className="spark-empty">{points.length ? 'Single detection so far' : 'No flux measurements'}</p>
  const xs = points.map(point => point.x), ys = points.map(point => point.y), minX = Math.min(...xs), minY = Math.min(...ys), spanX = Math.max(...xs) - minX || 1, spanY = Math.max(...ys) - minY || 1
  return <svg className="sparkline" viewBox="0 0 240 48" role="img" aria-label={`PSF flux over ${points.length} detections`}>{points.map((point, index) => <circle key={index} cx={6 + (point.x - minX) / spanX * 228} cy={42 - (point.y - minY) / spanY * 36} r={points.length > 60 ? 1.8 : 3} />)}</svg>
}

function AlertCard({ object, index, highlighted, onHighlight, onOpen }: { object: SearchObject; index: number; highlighted: boolean; onHighlight: (id: string | null) => void; onOpen: (id: string) => void }) {
  const [detail, setDetail] = useState<ObjectDetails | null>(null), [failed, setFailed] = useState(false), [missingCutout, setMissingCutout] = useState('')
  const alertId = object.last_alert_dia_source_id
  useEffect(() => { let cancelled = false; setFailed(false); loadDetail(object).then(result => !cancelled && setDetail(result)).catch(() => !cancelled && setFailed(true)); return () => { cancelled = true } }, [object.dia_object_id, alertId])
  const id = object.dia_object_id
  const source = detail?.sources.find(item => item.dia_source_id === alertId) ?? detail?.sources.at(-1)
  const label = detail?.enrichments.find(item => item.dia_source_id === source?.dia_source_id && item.value?.label)?.value?.label
  const hasCutout = !failed && (!source || missingCutout !== source.dia_source_id)
  return <button className={`alert-card ${highlighted ? 'highlighted' : ''} ${hasCutout ? '' : 'no-cutout'}`} style={{ animationDelay: `${index * 60}ms` }} onClick={() => onOpen(id)} onMouseEnter={() => onHighlight(id)} onMouseLeave={() => onHighlight(null)} onFocus={() => onHighlight(id)} onBlur={() => onHighlight(null)}>
    {hasCutout && <span className="alert-cutout">{source ? <FitsCutout src={source.cutout_difference || `/api/cutouts/${source.dia_source_id}/difference.fits`} alt="Difference image cutout" onUnavailable={() => setMissingCutout(source.dia_source_id)} /> : <span className="skeleton" />}</span>}
    <span className="alert-body">
      <code>{id}</code>
      <span className="alert-when">{object.last_alert_mjd_tai != null ? `Observed ${formatMjdDateTime(Number(object.last_alert_mjd_tai))}` : 'Observation time unavailable'}</span>
      <span className="alert-tags">{source?.band && <i>{source.band}</i>}{source?.snr != null && <i>S/N {Number(source.snr).toFixed(1)}</i>}{source?.reliability != null && <i>Reliability {Number(source.reliability).toFixed(2)}</i>}{label && <i className="label">{label.replaceAll('_', ' ')}</i>}</span>
    </span>
    <span className="alert-curve">{detail ? <Sparkline sources={detail.sources} /> : failed ? <span className="spark-empty">Details unavailable</span> : <span className="skeleton" />}</span>
  </button>
}

export default function Home({ onSearch, onOpenObject }: { onSearch: (query: string) => void; onOpenObject: (id: string) => void }) {
  const [objects, setObjects] = useState<SearchObject[]>([]), [error, setError] = useState(''), [loading, setLoading] = useState(true), [highlighted, setHighlighted] = useState<string | null>(null)
  const request = useRef<AbortController | null>(null)
  const load = useCallback(() => {
    request.current?.abort(); const controller = new AbortController(); request.current = controller; setLoading(true)
    searchObjects(`last:${FIELD_COUNT}`, FIELD_COUNT, controller.signal).then(result => { if (!controller.signal.aborted) { setObjects(result.objects); setError('') } }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not load the latest alerts.') }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
  }, [])
  useEffect(() => { load(); const timer = window.setInterval(() => { if (!document.hidden) load() }, REFRESH_MS); return () => { window.clearInterval(timer); request.current?.abort() } }, [load])
  const newest = objects[0], published = newest?.last_published_at
  return <div className="page home-page">
    <section className="hero">
      <div className="hero-copy">
        <h1>The changing sky, seen by Roman</h1>
        <p>Arandu receives alerts from the Roman Space Telescope and makes them searchable, with light curves, cutouts and classifications.</p>
        <SearchBox onSearch={onSearch} />
        <div className="hero-shortcuts">{newest?.last_dia_source_mjd_tai != null && <button onClick={() => onSearch(`date:${mjdDay(Number(newest.last_dia_source_mjd_tai))} reliability:0.9`)}>Best of the latest night</button>}<button onClick={() => onSearch('last:25')}>Newest 25 detections</button>{newest && <button onClick={() => onSearch(`${Number(newest.ra).toFixed(5)} ${Number(newest.dec).toFixed(5)} 60`)}>Within 1′ of the latest alert</button>}</div>
      </div>
      <SkyField objects={objects} highlighted={highlighted} onHighlight={setHighlighted} onOpen={onOpenObject} />
    </section>
    <section className="latest" aria-busy={loading}>
      <div className="latest-heading"><div><h2>Latest alerts</h2><p>{published ? <time title={formatDateTimeUtc(published)}>Last published {relativeTime(parseUtc(published))}</time> : 'The most recently observed objects.'}</p></div><div className="latest-actions"><button className="icon-button" aria-label="Refresh latest alerts" title="Refresh latest alerts" onClick={load} disabled={loading}><RefreshCw size={17} className={loading ? 'spinning' : ''} /></button><button className="text-button" onClick={() => onSearch('last:100')}>See more <ArrowRight size={16} /></button></div></div>
      {error && <p className="error" role="alert">{error}{objects.length > 0 && ' Showing the last alerts received.'}</p>}
      {objects.length > 0 ? <div className="alert-grid">{objects.slice(0, CARD_COUNT).map((object, index) => <AlertCard key={object.dia_object_id} object={object} index={index} highlighted={highlighted === object.dia_object_id} onHighlight={setHighlighted} onOpen={onOpenObject} />)}</div>
        : loading ? <div className="alert-grid">{Array.from({ length: CARD_COUNT }, (_, index) => <div className="alert-card placeholder" key={index}><span className="skeleton" /></div>)}</div>
        : !error && <div className="empty-results"><p>No alerts have been published yet.</p></div>}
    </section>
  </div>
}
