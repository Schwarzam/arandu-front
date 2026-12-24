import { useEffect, useState } from 'react'
import { api, type SearchObject } from './shared'

export type NamedTarget = { source: string; name: string; type: string | null; redshift: number | null; ra: number | null; dec: number | null; separation_arcsec: number | null; url: string | null }
export type NameResult = { name: string; targets: NamedTarget[]; unavailable: string[]; radius_arcsec: number; moving: boolean; objects: SearchObject[] }

export const resolveName = (name: string, signal?: AbortSignal) => api<NameResult>(`/api/names/resolve?name=${encodeURIComponent(name)}`, { signal })

const facts = (item: NamedTarget) => [item.type, item.redshift !== null && item.redshift > 0 && `z ${item.redshift.toFixed(4)}`].filter(Boolean).join(' · ')
const NameLink = ({ item }: { item: NamedTarget }) => item.url ? <a href={item.url} target="_blank" rel="noreferrer">{item.name}</a> : <b>{item.name}</b>
const Unavailable = ({ services }: { services: string[] }) => services.length ? <p className="names-note">Did not answer: {services.join(', ')}. Some names may be missing.</p> : null

export function NameTargets({ result, onSearch }: { result: NameResult; onSearch: (query: string) => void }) {
  const place = result.targets.find(item => item.ra !== null && item.dec !== null)
  return <section className="name-result" aria-label={`Names found for ${result.name}`}>
    {result.targets.length ? <ul>{result.targets.map(item => <li key={`${item.source}-${item.name}`}><NameLink item={item} /><span>{facts(item)}</span><span>{item.ra !== null && item.dec !== null && `RA ${item.ra.toFixed(5)}° · Dec ${item.dec.toFixed(5)}°`}</span><small>{item.source}</small></li>)}</ul> : <p>No service recognises “{result.name}”. For a classification label, search classification:{result.name.replaceAll(' ', '_')}.</p>}
    {place && !result.moving && <div className="name-actions"><p>{result.objects.length ? `Objects within ${result.radius_arcsec}″, or with this name in their alerts.` : `Arandu has no detections within ${result.radius_arcsec}″.`}</p>{[60, 600].map(radius => <button key={radius} onClick={() => onSearch(`${place.ra!.toFixed(6)} ${place.dec!.toFixed(6)} ${radius}`)}>Search {radius / 60}′ around it</button>)}</div>}
    {result.moving && <p>This object moves, so the results are the detections whose alerts list it.</p>}
    <Unavailable services={result.unavailable} />
  </section>
}

export function ObjectNames({ id }: { id: string }) {
  const [result, setResult] = useState<{ names: NamedTarget[]; unavailable: string[] } | null>(null), [error, setError] = useState(false), [all, setAll] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setResult(null); setError(false); setAll(false)
    api<{ names: NamedTarget[]; unavailable: string[] }>(`/api/objects/${id}/names`, { signal: controller.signal }).then(setResult).catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [id])
  const names = result?.names ?? []
  return <section className="object-names"><h3>Nearby names</h3>
    {error ? <p className="muted">Names could not be loaded.</p> : !result ? <span className="skeleton" role="status" aria-label="Loading names" /> : names.length ? <>
      <ul>{names.slice(0, all ? undefined : 5).map(item => <li key={`${item.source}-${item.name}`}><NameLink item={item} /><span>{facts(item)}</span><span className="name-distance">{item.separation_arcsec !== null ? `${item.separation_arcsec.toFixed(2)}″ away` : ''}</span><small>{item.source}</small></li>)}</ul>
      {names.length > 5 && <button className="text-button" onClick={() => setAll(value => !value)}>{all ? 'Show fewer' : `Show all ${names.length}`}</button>}
      <p className="names-note">A nearby name is not always the same source. Check the distance.</p>
    </> : <p className="muted">No catalogued name near this object.</p>}
    {result && <Unavailable services={result.unavailable} />}
  </section>
}
