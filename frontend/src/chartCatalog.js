// Shared chart registry. Mirrors the backend catalog in ai/plan.py:
// ids, components and eligibility hints must stay in sync so AI plan
// entries (`charts`, `hidden_charts`) resolve to the local chart components.
import { createElement } from 'react'
import {
  ActivityFrequencyChart,
  BottleneckChart,
  CaseDurationChart,
  CaseStartsChart,
  DurationBoxChart,
  DurationEventsChart,
  IncomingWaitChart,
} from './components/Charts'

const DEFINITIONS = [
  {
    id: 'activity_frequency',
    label: 'Activity frequency',
    subtitle: 'Events per activity',
    component: 'ActivityFrequencyChart',
    usefulWhen: 'activities differ clearly in how often they occur',
    uselessWhen: 'all counts nearly equal',
    requires: ['activity_frequency'],
    render: (data) => createElement(ActivityFrequencyChart, { data: data.activity_frequency }),
  },
  {
    id: 'case_duration',
    label: 'Case duration',
    subtitle: 'End-to-end duration per case',
    component: 'CaseDurationChart',
    usefulWhen: 'case durations vary across cases',
    uselessWhen: 'all durations zero or identical',
    requires: ['cases'],
    render: (data) => createElement(CaseDurationChart, { data: data.cases }),
  },
  {
    id: 'bottleneck',
    label: 'Bottlenecks',
    subtitle: 'Average wait per transition, longest first.',
    component: 'BottleneckChart',
    usefulWhen: 'transitions differ in average waiting time',
    uselessWhen: 'no transitions with waiting time',
    requires: ['dfg.edges'],
    render: (data) => createElement(BottleneckChart, { edges: data.dfg?.edges ?? [] }),
  },
  {
    id: 'incoming_wait',
    label: 'Incoming wait by activity',
    subtitle: 'Average wait before each activity',
    component: 'IncomingWaitChart',
    usefulWhen: 'some activities accumulate longer incoming waits',
    uselessWhen: 'no transitions with waiting time',
    requires: ['dfg.edges'],
    render: (data) => createElement(IncomingWaitChart, { dfg: data.dfg }),
  },
  {
    id: 'case_starts',
    label: 'Cases started over time',
    subtitle: 'New cases per day',
    component: 'CaseStartsChart',
    usefulWhen: 'cases start across many dates with possible spikes or gaps',
    uselessWhen: 'fewer than 3 distinct start dates',
    requires: ['cases.start'],
    render: (data) => createElement(CaseStartsChart, { cases: data.cases }),
  },
  {
    id: 'duration_vs_events',
    label: 'Duration vs events',
    subtitle: 'Each dot is a case',
    component: 'DurationEventsChart',
    usefulWhen: 'case duration changes with the number of events',
    uselessWhen: 'no variation in event count',
    requires: ['cases.events'],
    render: (data) => createElement(DurationEventsChart, { cases: data.cases }),
  },
  {
    id: 'duration_by_path',
    label: 'Duration spread by path',
    subtitle: 'Main path compared with variants',
    component: 'DurationBoxChart',
    usefulWhen: 'variants have clearly different duration distributions',
    uselessWhen: 'only one variant',
    requires: ['cases.is_variant'],
    render: (data) => createElement(DurationBoxChart, { cases: data.cases }),
  },
]

// Public catalog entries: { id, label, subtitle, component, usefulWhen, uselessWhen, requires }.
export const CHART_CATALOG = DEFINITIONS.map(({ render, ...entry }) => entry)

export const CATALOG_BY_ID = Object.fromEntries(CHART_CATALOG.map((chart) => [chart.id, chart]))

export const CHART_IDS = CHART_CATALOG.map((chart) => chart.id)

const RENDERERS = Object.fromEntries(DEFINITIONS.map((chart) => [chart.id, chart.render]))

export function renderChart(id, data) {
  const render = RENDERERS[id]
  if (!render || !data) return null
  return render(data)
}

// Safe fallback layout used before a plan arrives (or when it failed / was
// cancelled), mirroring the Classic dashboard's chart set so the AI view is
// never empty while a plan is loading.
export const DEFAULT_CHART_PLAN = [
  { id: 'bottleneck', size: 'full' },
  { id: 'activity_frequency', size: 'half' },
  { id: 'case_duration', size: 'half' },
  { id: 'incoming_wait', size: 'third' },
  { id: 'case_starts', size: 'third' },
  { id: 'duration_vs_events', size: 'third' },
  { id: 'duration_by_path', size: 'full' },
]
