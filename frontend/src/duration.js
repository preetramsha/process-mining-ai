// Human-readable durations for values the API reports in hours.
// e.g. 5011.41 -> "6mo 26d", 16515.98 -> "1y 10mo", 1.5 -> "1h 30m".
// Units: y = year (365.25d), mo = month (365.25/12 d), d, h, m, s.

const MINUTE_H = 1 / 60
const HOUR_H = 1
const DAY_H = 24
const MONTH_H = (365.25 / 12) * 24
const YEAR_H = 365.25 * 24

const UNITS = [
  ['y', YEAR_H],
  ['mo', MONTH_H],
  ['d', DAY_H],
  ['h', HOUR_H],
  ['m', MINUTE_H],
  ['s', 1 / 3600],
]

function toValidHours(hours) {
  const value = Number(hours)
  return Number.isFinite(value) && value > 0 ? value : 0
}

// Full form: the two largest non-zero units, e.g. "1y 10mo", "2d 4h", "45m".
export function formatDuration(hours) {
  if (hours == null || !Number.isFinite(Number(hours))) return '—'
  let remaining = toValidHours(hours)
  if (remaining === 0) return '0s'
  const parts = []
  for (const [suffix, unitHours] of UNITS) {
    if (remaining < unitHours) continue
    const count = Math.floor(remaining / unitHours)
    if (count > 0) {
      parts.push(`${count}${suffix}`)
      remaining -= count * unitHours
    }
    if (parts.length === 2) break
  }
  return parts.length ? parts.join(' ') : '0s'
}

function trimDecimal(value) {
  return `${Number(value.toFixed(1))}`
}

// Compact form for axis ticks and edge labels: one unit, e.g. "1.9y", "6.8mo".
export function formatDurationShort(hours) {
  if (hours == null || !Number.isFinite(Number(hours))) return '—'
  const value = Number(hours)
  if (value === 0) return '0'
  if (value >= YEAR_H) return `${trimDecimal(value / YEAR_H)}y`
  if (value >= MONTH_H) return `${trimDecimal(value / MONTH_H)}mo`
  if (value >= 2 * DAY_H) return `${trimDecimal(value / DAY_H)}d`
  if (value >= HOUR_H) return `${trimDecimal(value)}h`
  return `${Math.round(value * 60)}m`
}
