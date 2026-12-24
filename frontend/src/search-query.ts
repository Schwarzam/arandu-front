export type Filters = Record<string, string>
export type Position = { ra: number; dec: number; radius: number }
export type ParsedQuery = { ok: true; query: string; label: string; filters: Filters; position?: Position; name?: string } | { ok: false; error: string }

export const BANDS = ['F062', 'F087', 'F106', 'F129', 'F146', 'F158', 'F184', 'F213']
export const CATALOGUES = ['solar-system', 'gaia', 'ned', 'star', 'galaxy']
export const FILTER_HELP: { key: string; help: string }[] = [
  { key: 'date', help: 'Observation date, MJD, or range' },
  { key: 'first', help: 'When the object was first detected' },
  { key: 'published', help: 'When Arandu received the alert' },
  { key: 'band', help: 'Roman filter, such as F158' },
  { key: 'snr', help: 'Minimum signal to noise' },
  { key: 'reliability', help: 'Minimum real/artifact score, 0 to 1' },
  { key: 'points', help: 'More than this many detections' },
  { key: 'change', help: 'brighter or fainter than the reference' },
  { key: 'match', help: 'Has a catalogue match' },
  { key: 'exclude', help: 'Has no catalogue match' },
  { key: 'classification', help: 'Classification label' },
  { key: 'last', help: 'Limit to the newest results' },
  { key: 'id', help: 'One exact object' },
  { key: 'name', help: 'A name such as SN 2018cow or M31' },
]

const DEFAULT_RADIUS = 10
const MAX_RADIUS = 7200
const NUMBER = String.raw`\d+(?:\.\d+)?`
const RADIUS = String.raw`(${NUMBER})\s*(arcsec|arcmin|deg|''|"|″|'|′|°|s|m|d)?(?:\s*/\s*3600)?`
const DECIMAL = new RegExp(`^([+-]?${NUMBER})\\s+([+-]?${NUMBER})(?:\\s+${RADIUS})?$`, 'i')
const SEXAGESIMAL = new RegExp(String.raw`^(\d{1,2})(?:\s*[h:]\s*|\s+)(\d{1,2})(?:\s*[m:]\s*|\s+)(${NUMBER})\s*s?\s*([+-]|\s)\s*(\d{1,2})(?:\s*[d°:]\s*|\s+)(\d{1,2})(?:\s*[m'′:]\s*|\s+)(${NUMBER})(?:\s*(?:s|''|"|″))?(?:\s+${RADIUS})?$`, 'i')
const MOMENT = String.raw`(?:\d{4}-\d{2}-\d{2}|\d{5}(?:\.\d+)?|\d{1,4}[hd]|today|yesterday)`
const TIME = new RegExp(`^(?:${MOMENT}|${MOMENT}\\.\\.(?:${MOMENT})?|\\.\\.${MOMENT})$`, 'i')
const LABELS: Record<string, (value: string) => string> = {
  id: value => `Object ${value}`, last: value => `up to ${value} results`, date: value => `observed ${value}`, first: value => `first detected ${value}`, published: value => `published ${value}`,
  band: value => value.replaceAll(',', ' or '), snr: value => `|S/N| ≥ ${value}`, reliability: value => `reliability ≥ ${value}`, points: value => `more than ${value} detections`, change: value => `${value} than the reference`,
  match: value => `with a ${value} match`, exclude: value => `no ${value} match`, classification: value => `classified ${value}`,
}

function radiusArcsec(value?: string, unit?: string) {
  if (!value) return DEFAULT_RADIUS
  const name = (unit ?? '').toLowerCase()
  const factor = ['arcmin', "'", '′', 'm'].includes(name) ? 60 : ['deg', '°', 'd'].includes(name) ? 3600 : 1
  return Number((Number(value) * factor).toFixed(3))
}

function parsePosition(text: string): Position | string {
  const cone = text.replace(/,/g, ' ').replace(/\s+/g, ' ').trim()
  const decimal = cone.match(DECIMAL), sexagesimal = decimal ? null : cone.match(SEXAGESIMAL)
  let ra: number, dec: number, radius: number
  if (decimal) {
    ra = Number(decimal[1]); dec = Number(decimal[2]); radius = radiusArcsec(decimal[3], decimal[4])
  } else if (sexagesimal) {
    const [, h, m, s, sign, d, arcmin, arcsec, size, unit] = sexagesimal
    if ([m, s, arcmin, arcsec].some(part => Number(part) >= 60)) return 'Minutes and seconds must be below 60.'
    ra = 15 * (Number(h) + Number(m) / 60 + Number(s) / 3600)
    dec = (sign === '-' ? -1 : 1) * (Number(d) + Number(arcmin) / 60 + Number(arcsec) / 3600)
    radius = radiusArcsec(size, unit)
  } else return 'Use a name, an object ID, a position (RA Dec radius), or filters such as date:2026-12-08.'
  if (ra < 0 || ra >= 360) return 'RA must be between 0 and 360°.'
  if (Math.abs(dec) > 90) return 'Dec must be between −90 and 90°.'
  if (radius <= 0 || radius > MAX_RADIUS) return 'The radius must be above 0 and at most 7200″ (2°).'
  return { ra, dec, radius }
}

function filterError(key: string, value: string) {
  if (!LABELS[key]) return `“${key}:” is not a filter.`
  const items = value.toLowerCase().split(',')
  if (['date', 'first', 'published'].includes(key) && !TIME.test(value)) return `${key}: takes 2026-12-08, 2026-12-01..2026-12-08, an MJD, or 7d.`
  if (key === 'band' && items.some(item => !BANDS.includes(item.toUpperCase()))) return `band: accepts ${BANDS.join(', ')}.`
  if (['match', 'exclude'].includes(key) && items.some(item => !CATALOGUES.includes(item))) return `${key}: accepts ${CATALOGUES.join(', ')}.`
  if (key === 'change' && !['brighter', 'fainter'].includes(value.toLowerCase())) return 'change: accepts brighter or fainter.'
  if (['id', 'last', 'points'].includes(key) && !/^\d+$/.test(value)) return `${key}: needs a whole number.`
  if (['snr', 'reliability'].includes(key) && !/^\d+(\.\d+)?$/.test(value)) return `${key}: needs a number.`
  if (key === 'reliability' && Number(value) > 1) return 'reliability: goes from 0 to 1.'
  return null
}

export const buildQuery = (filters: Filters, position = '') => [position.trim(), ...FILTER_HELP.map(({ key }) => filters[key] && `${key}:${filters[key]}`)].filter(Boolean).join(' ')

// Anything with a letter that does not start like coordinates.
const looksLikeName = (text: string) => /[a-z]/i.test(text) && !/^[+-]?\d+(?:[.:,]|\s*h\s*\d|\s+[+-]?\d)/i.test(text)
function parseName(name: string): ParsedQuery {
  if (!/^(?=.*[a-z])[\w +\-.*[\]()'/]{2,80}$/i.test(name)) return { ok: false, error: "Names use letters, numbers, spaces, and + - . * [ ] ( ) ' /" }
  return { ok: true, query: `name:${name}`, label: `Look up the name “${name}”`, filters: {}, name }
}

/** Turn what a person types or pastes into the backend's discovery language. */
export function parseQuery(raw: string): ParsedQuery | null {
  const text = raw.trim().replace(/[−–]/g, '-').replace(/\s+/g, ' ').replace(/^cone\s*:/i, '').replace(/\bmin_points\b/gi, 'points').replace(/\b(points|snr|reliability)\s*>=?\s*(?=\d)/gi, '$1:')
  if (!text) return null
  const named = text.match(/^name\s*:\s*(.*)$/i)?.[1]
  if (named !== undefined) return named ? parseName(named) : { ok: false, error: 'Add a value after name:' }
  if (/\sname\s*:/i.test(text)) return { ok: false, error: 'Use name: by itself.' }
  const filters: Filters = {}
  let error: string | null = null
  const rest = text.replace(/(^|\s)([a-z_]+)\s*:\s*(\S*)/gi, (_, space: string, name: string, value: string) => {
    const key = name.toLowerCase()
    error ??= !value && LABELS[key] ? `Add a value after ${key}:` : key in filters ? `Use ${key}: only once.` : filterError(key, value)
    filters[key] = value
    return space
  }).replace(/\s+/g, ' ').trim()
  if (error) return { ok: false, error }

  let position: Position | undefined
  // Bare values that can only mean one thing do not need a filter name.
  const implied = /^\d{6,}$/.test(rest) ? 'id' : BANDS.includes(rest.toUpperCase()) ? 'band' : /^\d{4}-\d{2}-\d{2}(\.\.(\d{4}-\d{2}-\d{2})?)?$/.test(rest) ? 'date' : /^[a-z][\w.-]*_[\w.-]*$/i.test(rest) ? 'classification' : null
  if (implied) {
    if (filters[implied]) return { ok: false, error: `Use ${implied}: only once.` }
    filters[implied] = rest
  } else if (looksLikeName(rest)) {
    if (Object.keys(filters).length) return { ok: false, error: 'Search a name by itself, then add filters to its position.' }
    return parseName(rest)
  } else if (rest) {
    const parsed = parsePosition(rest)
    if (typeof parsed === 'string') return { ok: false, error: parsed }
    position = parsed
  }
  if (filters.id && (position || Object.keys(filters).length > 1)) return { ok: false, error: 'Use an object ID by itself.' }
  if ((filters.match || filters.exclude) && !position && !filters.date && !filters.published) return { ok: false, error: 'Add a position or a date to match: and exclude:.' }
  const labels = [position && `RA ${position.ra.toFixed(5)}° · Dec ${position.dec.toFixed(5)}° · within ${position.radius}″`, ...FILTER_HELP.map(({ key }) => filters[key] && LABELS[key](filters[key]))].filter(Boolean)
  return { ok: true, query: buildQuery(filters, position && `${position.ra.toFixed(6)} ${position.dec.toFixed(6)} ${position.radius}`), label: labels.join(' · '), filters, position }
}
