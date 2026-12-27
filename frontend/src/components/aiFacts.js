// Formatting and lookup helpers shared by the AI panels (plan + ask).
// Every figure shown on an AI card comes from `result.facts[].metrics`;
// plan/answer prose is rendered as plain text and never supplies numbers.
import { formatDuration } from '../duration'

export const METRIC_LABELS = {
  avg_hours: 'Avg',
  median_hours: 'Median',
  p90_hours: 'P90',
  max_hours: 'Max',
  min_hours: 'Min',
  total_wait_hours: 'Total wait',
  threshold_hours: 'Threshold',
  max_outlier_hours: 'Max outlier',
  main_avg_hours: 'Main path avg',
  avg_hours_spread: 'Avg spread',
  max_avg_hours: 'Longest avg wait',
  max_total_wait_hours: 'Largest total wait',
  count: 'Count',
  edge_count: 'Transitions',
  edges_with_wait: 'Edges with wait',
  case_count: 'Cases',
  total_cases: 'Total cases',
  total_events: 'Events',
  total_source_rows: 'Source rows',
  share_pct: 'Share',
  share_cases_pct: 'Cases affected',
  share_of_total_wait: 'Share of total wait',
  pct_of_avg_case: 'Of avg case',
  outlier_count: 'Outliers',
  ratio: 'Vs main path',
  variant_count: 'Variants',
  single_case_variants: 'Single-case variants',
  occurrences: 'Occurrences',
  extra_events: 'Extra events',
  single_event_cases: 'Single-event cases',
  non_dominant_end_cases: 'Other endings',
  zero_duration_cases: 'Zero duration',
  duplicate_events: 'Duplicates',
  missing_values: 'Missing values',
  out_of_order_events: 'Out of order',
  excluded_events: 'Excluded',
  invalid_events: 'Invalid',
  fixed_rows: 'Fixed rows',
  identical_timestamps: 'Same timestamps',
  distinct_days: 'Days with starts',
  span_days: 'Calendar span (days)',
  mean_per_day: 'Mean per day',
  peak_cases: 'Peak starts',
  peak_zscore: 'Peak z-score',
  gap_days: 'Days without starts',
  max_gap_days: 'Longest gap (days)',
  group_count: 'Groups',
  sample_size: 'Cases covered',
  eligible_groups: 'Eligible groups',
  min_group_size: 'Min group size',
  rework_rate_spread: 'Rework-rate spread',
  variant_mix_spread: 'Variant-mix spread',
  resource_count: 'Resources',
  event_count: 'Events',
  top_share_pct: 'Top resource share',
  hhi: 'Concentration (HHI)',
  top_events: 'Top resource events',
  handover_cases: 'Cases with handover',
  handover_share_pct: 'Handover share',
  avg_handovers_per_case: 'Avg handovers',
  max_handovers: 'Max handovers',
}

// Relevant metrics per fact type, in display priority order. At most four
// present keys are shown per card.
const PREFERRED_METRICS = {
  wait_edge: ['avg_hours', 'median_hours', 'p90_hours', 'total_wait_hours'],
  wait_overview: ['edge_count', 'total_wait_hours', 'max_avg_hours', 'edges_with_wait'],
  variant_summary: ['avg_hours', 'share_pct', 'count', 'median_hours'],
  variant: ['avg_hours', 'share_pct', 'count', 'median_hours'],
  variant_slow: ['avg_hours', 'main_avg_hours', 'ratio', 'share_pct'],
  variant_tail: ['variant_count', 'case_count', 'share_pct', 'single_case_variants'],
  rework_repeat: ['case_count', 'share_pct', 'extra_events'],
  rework_self_loop: ['occurrences', 'case_count', 'share_cases_pct'],
  rework_loop: ['occurrences', 'case_count', 'share_cases_pct'],
  ending_unfinished: ['case_count', 'share_pct', 'single_event_cases', 'non_dominant_end_cases'],
  ending_start: ['count', 'share_pct'],
  ending_end: ['count', 'share_pct'],
  duration_distribution: ['median_hours', 'p90_hours', 'max_hours', 'avg_hours'],
  duration_outliers: ['outlier_count', 'threshold_hours', 'max_outlier_hours', 'share_pct'],
  volume_starts: ['distinct_days', 'peak_cases', 'gap_days', 'mean_per_day'],
  segment: ['group_count', 'sample_size', 'avg_hours_spread', 'rework_rate_spread'],
  data_quality: ['duplicate_events', 'missing_values', 'out_of_order_events', 'total_events'],
  resource_workload: ['resource_count', 'top_share_pct', 'hhi', 'event_count'],
  resource_handover: ['handover_cases', 'handover_share_pct', 'avg_handovers_per_case', 'max_handovers'],
}

// Fraction metrics (0..1) that read best as percentages. Keys ending in
// `_pct` are already percentages and are handled separately.
const FRACTION_KEYS = new Set([
  'share_of_total_wait',
  'pct_of_avg_case',
  'rework_rate_spread',
  'variant_mix_spread',
  'variant_share',
])

const RATIO_KEYS = new Set(['ratio'])

function formatNumber(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  if (Number.isInteger(value)) return String(value)
  const abs = Math.abs(value)
  if (abs >= 100) return String(Math.round(value))
  if (abs >= 1) return String(Number(value.toFixed(1)))
  return String(Number(value.toPrecision(2)))
}

export function humanizeKey(key) {
  if (METRIC_LABELS[key]) return METRIC_LABELS[key]
  const text = String(key ?? '')
    .replace(/_hours$/, '')
    .replace(/_pct$/, '')
    .replace(/_/g, ' ')
    .trim()
  if (!text) return 'Value'
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function metricLabel(key) {
  return humanizeKey(key)
}

export function formatMetricValue(key, value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const name = String(key ?? '')
  if (name.endsWith('_hours')) return formatDuration(value)
  if (name.endsWith('_pct')) return `${formatNumber(value)}%`
  if (FRACTION_KEYS.has(name)) return `${formatNumber(value * 100)}%`
  if (RATIO_KEYS.has(name)) return `${formatNumber(value)}×`
  return formatNumber(value)
}

export function metricsForFact(fact, limit = 4) {
  const metrics = fact && typeof fact.metrics === 'object' && fact.metrics ? fact.metrics : {}
  const keys = Object.keys(metrics)
  const isNumber = (v) => typeof v === 'number' && Number.isFinite(v)
  const preferred = PREFERRED_METRICS[fact?.type]
  const picked = []
  const seen = new Set()
  if (Array.isArray(preferred)) {
    for (const key of preferred) {
      if (picked.length >= limit) break
      if (seen.has(key) || !isNumber(metrics[key])) continue
      picked.push(key)
      seen.add(key)
    }
  } else {
    // Unknown fact types: numeric metrics only, excluding booleans and
    // nested structures such as `by_group`.
    for (const key of keys) {
      if (picked.length >= limit) break
      if (key === 'by_group' || seen.has(key) || !isNumber(metrics[key])) continue
      picked.push(key)
      seen.add(key)
    }
  }
  return picked.map((key) => ({
    key,
    label: metricLabel(key),
    value: formatMetricValue(key, metrics[key]),
  }))
}

export function factMap(facts) {
  const map = new Map()
  if (!Array.isArray(facts)) return map
  for (const fact of facts) {
    if (fact && typeof fact.id === 'string') map.set(fact.id, fact)
  }
  return map
}

export function factHasTarget(fact) {
  const refs = fact?.refs
  if (!refs || typeof refs !== 'object') return false
  if (Number.isInteger(refs.variant_index)) return true
  if (Array.isArray(refs.case_ids) && refs.case_ids.length > 0) return true
  if (refs.edge && typeof refs.edge === 'object') return true
  if (Array.isArray(refs.edges) && refs.edges.length > 0) return true
  if (Array.isArray(refs.nodes) && refs.nodes.length > 0) return true
  return false
}

// Short human label for a cited fact chip.
export function factShortLabel(fact) {
  if (!fact || typeof fact !== 'object') return 'Fact'
  const refs = fact.refs && typeof fact.refs === 'object' ? fact.refs : {}
  switch (fact.type) {
    case 'wait_edge':
      return refs.edge ? `${refs.edge.source} → ${refs.edge.target}` : 'Transition wait'
    case 'wait_overview':
      return 'Waiting time overview'
    case 'variant_summary':
      return 'Main path'
    case 'variant':
      return Number.isInteger(refs.variant_index) ? `Variant ${refs.variant_index + 1}` : 'Variant'
    case 'variant_slow':
      return Number.isInteger(refs.variant_index)
        ? `Slow variant ${refs.variant_index + 1}`
        : 'Slow variant'
    case 'variant_tail':
      return 'Less common variants'
    case 'rework_repeat':
      return 'Repeated activities'
    case 'rework_self_loop':
      return Array.isArray(refs.nodes) && refs.nodes.length
        ? `Self-loop: ${refs.nodes.join(', ')}`
        : 'Consecutive identical steps'
    case 'rework_loop':
      return Array.isArray(refs.nodes) && refs.nodes.length
        ? `Loop: ${refs.nodes.join(' → ')}`
        : 'Back-and-forth loop'
    case 'ending_start':
      return Array.isArray(refs.nodes) && refs.nodes.length
        ? `Start: ${refs.nodes[0]}`
        : 'Start activity'
    case 'ending_end':
      return Array.isArray(refs.nodes) && refs.nodes.length
        ? `End: ${refs.nodes[0]}`
        : 'End activity'
    case 'ending_unfinished':
      return 'Uncommon endings'
    case 'duration_distribution':
      return 'Duration distribution'
    case 'duration_outliers':
      return 'Long-running outlier cases'
    case 'volume_starts':
      return 'Case start volume'
    case 'segment':
      return refs.attribute ? `Segment: ${refs.attribute}` : 'Segment comparison'
    case 'data_quality':
      return 'Data quality'
    case 'resource_workload':
      return 'Resource workload'
    case 'resource_handover':
      return 'Resource handovers'
    default:
      return String(fact.type ?? 'Fact')
        .replace(/_/g, ' ')
        .replace(/^\w/, (c) => c.toUpperCase())
  }
}

// ---- Result metadata formatting -------------------------------------------

export function formatUsd(cost) {
  if (typeof cost !== 'number' || !Number.isFinite(cost) || cost <= 0) return ''
  if (cost >= 1) return `$${cost.toFixed(2)}`
  if (cost >= 0.01) return `$${cost.toFixed(4)}`
  return `$${cost.toFixed(6)}`
}

export function formatLatency(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return ''
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms)}ms`
}

export function formatTokenUsage(tokens) {
  if (!tokens || typeof tokens !== 'object') return ''
  const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
  const input = num(tokens.input)
  const output = num(tokens.output)
  const reasoning = num(tokens.reasoning)
  if (input === null && output === null && reasoning === null) return ''
  const parts = []
  if (input !== null || output !== null) {
    parts.push(`${input ?? 0} in / ${output ?? 0} out`)
  }
  if (reasoning !== null && reasoning > 0) parts.push(`${reasoning} reasoning`)
  return `Tokens: ${parts.join(' + ')}`
}

export function formatGeneratedAt(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

export function isAiGenerated(result) {
  if (!result || result.source !== 'ai') return false
  return result.meta?.ai_generated !== false
}

export function isAiConfigured(status) {
  return Boolean(status && status.enabled === true && status.provider_id && status.model_id)
}

export function isAiReady(status) {
  if (!isAiConfigured(status)) return false
  if (status.sidecar_reachable === false || status.sidecar_ready === false) return false
  return true
}

// Rule-based fallbacks caused by configuration or the default auto mode are
// not failures; anything else (timeouts, provider errors) can be retried.
export function isConfigFallbackReason(reason) {
  const text = String(reason ?? '').toLowerCase()
  if (!text) return false
  return (
    text.includes('ai is off') ||
    text.includes('auto-generation') ||
    text.includes('auto generation') ||
    text.includes('no provider') ||
    text.includes('not configured') ||
    text.includes('disabled')
  )
}
