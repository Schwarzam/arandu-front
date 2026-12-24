import { useEffect, useRef, useState } from 'react'
import { Line } from 'react-chartjs-2'
import { RefreshCw } from 'lucide-react'
import { api, formatDateTimeUtc, formatMjdDateTime, formatNumber, formatPercent, themeColor } from './shared'

type State = 'operational' | 'degraded' | 'down' | 'unknown'
type Slot = 'up' | 'partial' | 'down' | 'unknown'
type Service = { key: string; name: string; purpose: string; state: State; detail: string; slots: Slot[] | null; uptime: number | null; note?: string | null }
type Enricher = { name: string; phase?: string; version?: string | null; messages?: number | string | null; last_elapsed_ms?: number | string | null; reporting: boolean; has_results: boolean }
type PortalStatus = { checked_at: string; overall: State; summary: string; monitor: { updated_at: string | null; fresh: boolean }; window: { start: string; slot_minutes: number }; services: Service[]; queues: Record<string, (number | null)[]>; activity: { last_published: string | null; last_observed_mjd: number | null; objects?: number; alerts?: number }; enrichers: Enricher[] }

const stateNames: Record<State, string> = { operational: 'Working', degraded: 'Partly working', down: 'Not working', unknown: 'Not checked' }
const slotNames: Record<Slot, string> = { up: 'Working', partial: 'Interrupted', down: 'Not working', unknown: 'Not checked' }
const clock = (value: number) => new Date(value).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

function Timeline({ service, start, minutes }: { service: Service; start: number; minutes: number }) {
  const [active, setActive] = useState<number | null>(null)
  if (!service.slots) return <p className="status-live">Checked live, no history</p>
  const time = (index: number) => start + index * minutes * 60_000
  return <div className="timeline">
    <div className="timeline-slots" role="img" aria-label={`Last 24 hours: ${service.uptime === null ? 'no completed checks' : `${formatPercent(service.uptime)} of checks passed`}`} onMouseLeave={() => setActive(null)}>{service.slots.map((slot, index) => <i key={index} className={slot} onMouseEnter={() => setActive(index)} />)}</div>
    <p>{active !== null ? `${clock(time(active))}–${clock(time(active + 1))} UTC: ${slotNames[service.slots[active]]}` : service.uptime === null ? 'No completed checks in 24 h' : `${formatPercent(service.uptime)} of checks passed in 24 h`}</p>
  </div>
}

export default function Status() {
  const [status, setStatus] = useState<PortalStatus | null>(null), [error, setError] = useState(''), [loading, setLoading] = useState(true)
  const request = useRef<AbortController | null>(null)
  const load = () => {
    request.current?.abort(); const controller = new AbortController(); request.current = controller; setLoading(true)
    api<PortalStatus>('/api/status', { cache: 'no-store', signal: controller.signal }).then(result => { setStatus(result); setError('') }).catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Could not load the status.') }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
  }
  useEffect(() => { load(); const refresh = window.setInterval(() => { if (!document.hidden) load() }, 60_000); return () => { window.clearInterval(refresh); request.current?.abort() } }, [])
  const start = status ? Date.parse(status.window.start) : 0, minutes = status?.window.slot_minutes ?? 30
  const peak = status ? Math.max(0, ...Object.values(status.queues).flat().map(value => value ?? 0)) : 0
  const queueNames: [string, string, string][] = [['intake', 'Intake', '--color-accent'], ['processing', 'Processing', '--color-text'], ['delivery', 'Delivery', '--color-accent-strong']]
  const queueData = { labels: status?.queues.intake.map((_, index) => clock(start + index * minutes * 60_000)) ?? [], datasets: queueNames.map(([key, label, color]) => ({ label, data: status?.queues[key] ?? [], borderColor: themeColor(color), backgroundColor: themeColor(color), borderWidth: 2, tension: .2, pointRadius: 0 })) }
  const queueOptions = { responsive: true, maintainAspectRatio: false, interaction: { mode: 'index' as const, intersect: false }, plugins: { legend: { position: 'top' as const } }, scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 8 }, title: { display: true, text: 'UTC' } }, y: { beginAtZero: true, ticks: { precision: 0 }, title: { display: true, text: 'Most alerts waiting' } } } }
  const hasResults = status?.enrichers.some(item => item.has_results)
  return <section className="page status-page">
    <div className="page-heading"><div><h2>Status</h2><p>Whether alerts are arriving and the portal can show them.</p></div><button className="icon-button" title="Refresh status" aria-label="Refresh status" onClick={load} disabled={loading}><RefreshCw size={18} className={loading ? 'spinning' : ''} /></button></div>
    {error && <p className="error" role="alert">{error}{status && ' Showing the last status received.'}</p>}
    {!status && !error && <div className="detail-loading" role="status"><span className="sr-only">Checking services…</span><span className="skeleton" /><span className="skeleton tall" /></div>}
    {status && <>
      <div className={`status-summary ${status.overall}`}><span className="state-dot" /><div><strong>{status.summary}</strong><p>Checked {formatDateTimeUtc(status.checked_at)}{!status.monitor.fresh && (status.monitor.updated_at ? ` · Pipeline monitor last reported ${formatDateTimeUtc(status.monitor.updated_at)}` : ' · Pipeline monitor is not available')}</p></div></div>
      <dl className="status-activity"><div><dt>Newest alert published</dt><dd>{status.activity.last_published ? formatDateTimeUtc(status.activity.last_published) : '—'}</dd></div><div><dt>Newest observation</dt><dd>{status.activity.last_observed_mjd != null ? formatMjdDateTime(Number(status.activity.last_observed_mjd)) : '—'}</dd></div><div><dt>Alerts</dt><dd>{formatNumber(status.activity.alerts)}</dd></div><div><dt>Objects</dt><dd>{formatNumber(status.activity.objects)}</dd></div></dl>
      <section className="status-list" aria-label="Services">{status.services.map(service => <article key={service.key} className={service.state}><div><h3>{service.name}</h3><p>{service.purpose}</p></div><div><strong><span className="state-dot" /> {stateNames[service.state]}</strong><p>{service.detail}{service.note && ` ${service.note}`}</p></div><Timeline service={service} start={start} minutes={minutes} /></article>)}</section>
      <p className="timeline-legend"><i className="up" /> Working <i className="partial" /> Interrupted <i className="down" /> Not working <i className="unknown" /> Not checked</p>
      <section className="status-section"><h3>Alerts waiting</h3>{peak > 0 ? <div className="uptime-chart"><Line data={queueData} options={queueOptions} /></div> : <p>No alerts have waited in a queue in the last 24 hours. This is normal between observing runs.</p>}</section>
      {status.enrichers.length > 0 && <section className="status-section"><h3>Enrichers</h3><p>{hasResults ? 'Programs that add classifications and measurements to alerts.' : 'These are configured, but the catalogue has no enrichment results yet, so classification searches return nothing.'}</p><ul>{status.enrichers.map(item => <li key={item.name}><b>{item.name}</b><span>{item.phase === 'late' ? 'Runs after storage' : 'Runs on arrival'}</span><span>{item.reporting ? [item.version && `v${item.version}`, item.messages != null && `${formatNumber(Number(item.messages))} alerts`, item.last_elapsed_ms != null && `last batch ${item.last_elapsed_ms} ms`].filter(Boolean).join(' · ') || 'Reporting' : 'No activity reported'}</span></li>)}</ul></section>}
    </>}
  </section>
}
