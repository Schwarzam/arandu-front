import { Children, isValidElement, type ReactNode, useEffect, useRef, useState } from 'react'

export type DayTotal = { day: string; detections: number }
export type Document = { path: string; title: string; section: string }
export type SearchObject = { dia_object_id: string; ra: number; dec: number; n_dia_sources?: number; separation_arcsec?: number; last_dia_source_mjd_tai?: number; last_alert_dia_source_id?: string; last_alert_mjd_tai?: number; last_published_at?: string; matched_mjd_tai?: number }
export type Source = { dia_source_id: string; midpoint_mjd_tai: number; band?: string; psf_flux?: number; psf_flux_err?: number; snr?: number; reliability?: number; ra?: number; dec?: number; published_at?: string; cutout_science?: string; cutout_template?: string; cutout_difference?: string }
export type Enrichment = { enrichment_id: string; dia_source_id: string; enricher_name: string; version: string; value?: { label?: string; score?: number; [key: string]: unknown }; additionals?: unknown; enriched_at?: string }
export type ObjectDetails = { object: SearchObject; sources: Source[]; enrichments: Enrichment[] }
export type MonitorStream = { ok: boolean; length: number; entries_added: number }
export type MonitorSnapshot = { timestamp: string; raw_stream: MonitorStream; ingest_stream: MonitorStream; delivery_stream?: MonitorStream; postgres: { ok: boolean; counts: Record<string, number> }; cutouts: { objects: number; exists: boolean }; metrics?: { enricher_plugins?: Record<string, { phase?: string; module?: string; status?: string; version?: string; messages?: number | string; last_elapsed_ms?: number | string }> } }
export type MonitorStatus = { latest: MonitorSnapshot; history: { timestamp: string; services: Record<string, boolean>; queue: { alerts: number; processing: number; delivery?: number } }[]; sample_count: number; all_services_healthy: boolean; monitor_stale?: boolean }
export const weekDays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
export const api = async <T,>(url: string, init?: RequestInit): Promise<T> => { const response = await fetch(url, { credentials: 'include', ...init }); if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || `Request failed (${response.status})`) }; return response.status === 204 ? (undefined as T) : response.json() as Promise<T> }
export const isoDate = (value: Date) => value.toISOString().slice(0, 10)
export const monthLabel = (value: Date) => value.toLocaleDateString(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' })
export const firstOfMonth = (value: Date) => new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth(), 1))
export const plusMonths = (value: Date, count: number) => new Date(Date.UTC(value.getUTCFullYear(), value.getUTCMonth() + count, 1))
export const themeColor = (token: string) => getComputedStyle(document.documentElement).getPropertyValue(token).trim()
export const formatNumber = (value: number | null | undefined) => value === null || value === undefined ? '—' : new Intl.NumberFormat().format(value)
export const formatPercent = (value: number) => new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 2 }).format(value)
export const formatDuration = (seconds: number) => { const total = Math.max(0, Math.floor(seconds)); const days = Math.floor(total / 86400), hours = Math.floor(total % 86400 / 3600), minutes = Math.floor(total % 3600 / 60); return days ? `${days}d ${hours}h ${minutes}m` : hours ? `${hours}h ${minutes}m` : `${minutes}m` }
export const formatDateTime = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium' })
// The API returns UTC timestamps without an offset, which Date would otherwise read as local time.
export const parseUtc = (value: string) => new Date(/(?:z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`)
export const formatDateTimeUtc = (value: string) => `${parseUtc(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium', timeZone: 'UTC' })} UTC`
export const displayDetailValue = (value: unknown) => value === null || value === undefined ? '—' : typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' ? String(value) : JSON.stringify(value)
export const coordinateContextUrl = (ra: number, dec: number) => `https://ai-scope.cbpf.br/coordinate-context?ra=${encodeURIComponent(String(ra))}&dec=${encodeURIComponent(String(dec))}&radius=1`
export const lapaSearchUrl = (ra: number, dec: number) => `https://lapa.cbpf.br/search?q=1&r=${encodeURIComponent(String(ra))}&d=${encodeURIComponent(String(dec))}&rad=5`
export const formatMjdDate = (value: number) => new Date((value - 40587) * 86_400_000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
export const formatMjdDateTime = (value: number) => `${formatMjdDate(value)} ${new Date((value - 40587) * 86_400_000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'UTC' })} UTC`
export const documentSlug = (path: string) => path.replace(/\.md$/i, '').split('/').map(part => part.replace(/^\[([^\]]+)\]\s*/, '$1 ').trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')).join('/')
export const documentUrl = (path: string) => `/docs/${documentSlug(path)}`
export const headingText = (children: ReactNode): string => Children.toArray(children).map(child => typeof child === 'string' || typeof child === 'number' ? String(child) : isValidElement<{ children?: ReactNode }>(child) ? headingText(child.props.children) : '').join('')
export const headingSlug = (children: ReactNode) => headingText(children).trim().toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^\w\s-]/g, '').replace(/[\s_-]+/g, '-').replace(/^-+|-+$/g, '')

export function renderFits(buffer: ArrayBuffer, canvas: HTMLCanvasElement) {
  const bytes = new Uint8Array(buffer), decoder = new TextDecoder('ascii')
  let header = new Map<string, string>(), headerEnd = -1, dataOffset = -1, width = 0, height = 0, bitpix = 0
  for (let hduOffset = 0; hduOffset + 80 <= bytes.length;) {
    const current = new Map<string, string>(); let currentHeaderEnd = -1
    for (let offset = hduOffset; offset + 80 <= bytes.length; offset += 80) {
      const card = decoder.decode(bytes.subarray(offset, offset + 80)), key = card.slice(0, 8).trim()
      if (key === 'END') { currentHeaderEnd = offset + 80; break }
      if (card[8] === '=') current.set(key, card.slice(10).split('/')[0].trim())
    }
    if (currentHeaderEnd < 0) break
    const currentBitpix = Number(current.get('BITPIX')), axes = Number(current.get('NAXIS'))
    const currentWidth = Number(current.get('NAXIS1')), currentHeight = Number(current.get('NAXIS2'))
    const extension = current.get('XTENSION') ?? ''
    const currentDataOffset = Math.ceil(currentHeaderEnd / 2880) * 2880
    if (axes >= 2 && Number.isInteger(currentWidth) && Number.isInteger(currentHeight) && currentWidth > 0 && currentHeight > 0 && [8, 16, 32, -32, -64].includes(currentBitpix) && (!extension || extension.includes('IMAGE'))) {
      header = current; headerEnd = currentHeaderEnd; dataOffset = currentDataOffset; width = currentWidth; height = currentHeight; bitpix = currentBitpix; break
    }
    const elementCount = axes > 0 ? Array.from({ length: axes }, (_, index) => Number(current.get(`NAXIS${index + 1}`))).reduce((total, size) => total * size, 1) : 0
    const dataBytes = elementCount * Math.abs(currentBitpix) / 8
    hduOffset = currentDataOffset + Math.ceil(dataBytes / 2880) * 2880
  }
  const bytesPerPixel = Math.abs(bitpix) / 8
  if (headerEnd < 0 || dataOffset < 0 || dataOffset + width * height * bytesPerPixel > bytes.length) throw new Error('Unsupported FITS image')
  const scale = Number(header.get('BSCALE') ?? 1), zero = Number(header.get('BZERO') ?? 0), view = new DataView(buffer), values = new Float32Array(width * height)
  for (let index = 0; index < values.length; index++) {
    const offset = dataOffset + index * bytesPerPixel
    const raw = bitpix === 8 ? view.getUint8(offset) : bitpix === 16 ? view.getInt16(offset, false) : bitpix === 32 ? view.getInt32(offset, false) : bitpix === -32 ? view.getFloat32(offset, false) : view.getFloat64(offset, false)
    values[index] = raw * scale + zero
  }
  const finite = Array.from(values).filter(Number.isFinite).sort((a, b) => a - b)
  if (!finite.length) throw new Error('FITS image has no finite pixels')
  const lo = finite[Math.floor((finite.length - 1) * .01)], hi = finite[Math.floor((finite.length - 1) * .99)], image = new ImageData(width, height)
  for (let index = 0; index < values.length; index++) {
    const intensity = !Number.isFinite(values[index]) || hi <= lo ? 0 : Math.max(0, Math.min(255, Math.round((values[index] - lo) * 255 / (hi - lo))))
    const pixel = index * 4; image.data[pixel] = intensity; image.data[pixel + 1] = intensity; image.data[pixel + 2] = intensity; image.data[pixel + 3] = 255
  }
  canvas.width = width; canvas.height = height; canvas.getContext('2d')?.putImageData(image, 0, 0)
}

export function FitsCutout({ src, alt, onUnavailable }: { src: string; alt: string; onUnavailable?: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null), [error, setError] = useState(false)
  useEffect(() => { let cancelled = false; setError(false); fetch(src, { cache: 'no-store' }).then(response => { if (!response.ok) throw new Error('Cutout unavailable'); return response.arrayBuffer() }).then(buffer => { if (!cancelled && canvas.current) renderFits(buffer, canvas.current) }).catch(() => { if (!cancelled) { setError(true); onUnavailable?.() } }); return () => { cancelled = true } }, [src])
  return error ? <p className="cutout-error">Unavailable</p> : <canvas ref={canvas} role="img" aria-label={alt} />
}
