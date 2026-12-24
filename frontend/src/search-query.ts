export type ParsedQuery = { ok: true; query: string; kind: string; label: string } | { ok: false; error: string }

const DEFAULT_RADIUS = 10
const MAX_RADIUS = 7200
const NUMBER = String.raw`\d+(?:\.\d+)?`
const RADIUS = String.raw`(${NUMBER})\s*(arcsec|arcmin|deg|''|"|″|'|′|°|s|m|d)?(?:\s*/\s*3600)?`
const DECIMAL = new RegExp(`^([+-]?${NUMBER})\\s+([+-]?${NUMBER})(?:\\s+${RADIUS})?$`, 'i')
const SEXAGESIMAL = new RegExp(String.raw`^(\d{1,2})(?:\s*[h:]\s*|\s+)(\d{1,2})(?:\s*[m:]\s*|\s+)(${NUMBER})\s*s?\s*([+-]|\s)\s*(\d{1,2})(?:\s*[d°:]\s*|\s+)(\d{1,2})(?:\s*[m'′:]\s*|\s+)(${NUMBER})(?:\s*(?:s|''|"|″))?(?:\s+${RADIUS})?$`, 'i')

function radiusArcsec(value?: string, unit?: string) {
  if (!value) return DEFAULT_RADIUS
  const name = (unit ?? '').toLowerCase()
  const factor = ['arcmin', "'", '′', 'm'].includes(name) ? 60 : ['deg', '°', 'd'].includes(name) ? 3600 : 1
  return Number((Number(value) * factor).toFixed(3))
}

/** Turn what a person types or pastes into the backend's discovery language. */
export function parseQuery(raw: string): ParsedQuery | null {
  const text = raw.trim().replace(/[−–]/g, '-').replace(/\s+/g, ' ')
  if (!text) return null

  if (/^\d{6,}$/.test(text)) return { ok: true, query: `id:${text}`, kind: 'Object ID', label: text }
  if (/\b(?:id|last|classification)\s*:/i.test(text)) {
    const value = (key: string) => text.match(new RegExp(`\\b${key}\\s*:\\s*([\\w.-]+)`, 'i'))?.[1]
    const id = value('id'), last = value('last'), label = value('classification')
    if (id) return { ok: true, query: text, kind: 'Object ID', label: id }
    if (last || label) return { ok: true, query: text, kind: label ? 'Classification' : 'Recent', label: [last && `newest ${last}`, label].filter(Boolean).join(' · ') }
    return { ok: false, error: 'Add a value after the colon, for example last:25.' }
  }
  if (/^[a-z][\w.-]*$/i.test(text)) return { ok: true, query: `classification:${text}`, kind: 'Classification', label: text }

  const pointsPattern = /\b(?:min_)?points\s*[:>]\s*(\d+)\b/i
  const points = text.match(pointsPattern)?.[1]
  const cone = text.replace(pointsPattern, '').replace(/^cone\s*:/i, '').replace(/,/g, ' ').replace(/\s+/g, ' ').trim()
  let ra: number, dec: number, radius: number
  const decimal = cone.match(DECIMAL), sexagesimal = decimal ? null : cone.match(SEXAGESIMAL)
  if (decimal) {
    ra = Number(decimal[1]); dec = Number(decimal[2]); radius = radiusArcsec(decimal[3], decimal[4])
  } else if (sexagesimal) {
    const [, h, m, s, sign, d, arcmin, arcsec, size, unit] = sexagesimal
    if (Number(m) >= 60 || Number(s) >= 60 || Number(arcmin) >= 60 || Number(arcsec) >= 60) return { ok: false, error: 'Minutes and seconds must be below 60.' }
    ra = 15 * (Number(h) + Number(m) / 60 + Number(s) / 3600)
    dec = (sign === '-' ? -1 : 1) * (Number(d) + Number(arcmin) / 60 + Number(arcsec) / 3600)
    radius = radiusArcsec(size, unit)
  } else return { ok: false, error: 'Use an object ID, a position (RA Dec radius), last:25, or a classification label.' }

  if (ra < 0 || ra >= 360) return { ok: false, error: 'RA must be between 0 and 360°.' }
  if (Math.abs(dec) > 90) return { ok: false, error: 'Dec must be between −90 and 90°.' }
  if (radius <= 0 || radius > MAX_RADIUS) return { ok: false, error: 'The radius must be above 0 and at most 7200″ (2°).' }
  const label = `RA ${ra.toFixed(5)}° · Dec ${dec.toFixed(5)}° · within ${radius}″${points ? ` · more than ${points} detections` : ''}`
  return { ok: true, query: `${ra.toFixed(6)} ${dec.toFixed(6)} ${radius}${points ? ` points:${points}` : ''}`, kind: 'Position', label }
}
