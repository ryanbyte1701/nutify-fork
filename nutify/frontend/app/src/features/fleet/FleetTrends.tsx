/**
 * Overview trends: power, load and input voltage for every UPS.
 *
 * Three charts (one per measure, so each keeps a single y-axis), one line per
 * UPS. A UPS keeps the same colour in every chart: colours follow the UPS's
 * position in the configured list (sorted by id), never its rank in the data.
 * The palette is the dataviz skill's validated categorical set, with its own
 * steps for light and dark mode.
 */

import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { LegacyApexChart } from '../../components/LegacyApexChart'
import {
  FLEET_HISTORY_WINDOWS,
  getFleetHistory,
  type FleetHistory,
  type FleetHistoryWindow,
} from '../../lib/api/fleet'

const SERIES_LIGHT = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
const SERIES_DARK = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']
/** More UPS units than colours: the rest share a neutral line (legend still names them). */
const SERIES_OVERFLOW = '#8a8f98'

const WINDOW_STORAGE_KEY = 'nutify.overview.trendsWindow'
const WINDOW_LABEL: Record<FleetHistoryWindow, string> = { '1h': '1 h', '6h': '6 h', '24h': '24 h', '7d': '7 days' }
const REFRESH_MS: Record<FleetHistoryWindow, number> = { '1h': 30_000, '6h': 60_000, '24h': 120_000, '7d': 600_000 }

type MetricKey = 'ups_realpower' | 'ups_load' | 'input_voltage'

const CHARTS: Array<{ key: MetricKey; title: string; unit: string; digits: number; icon: string; min?: number; max?: number }> = [
  { key: 'ups_realpower', title: 'Power', unit: 'W', digits: 0, icon: 'fa-bolt', min: 0 },
  { key: 'ups_load', title: 'Load', unit: '%', digits: 0, icon: 'fa-tachometer-alt', min: 0, max: 100 },
  { key: 'input_voltage', title: 'Input voltage', unit: 'V', digits: 1, icon: 'fa-plug' },
]

function readStoredWindow(): FleetHistoryWindow {
  try {
    const value = window.localStorage.getItem(WINDOW_STORAGE_KEY)
    if (value && (FLEET_HISTORY_WINDOWS as readonly string[]).includes(value)) return value as FleetHistoryWindow
  } catch {
    // storage unavailable
  }
  return '6h'
}

function useDarkMode(): boolean {
  const read = () => document.documentElement.getAttribute('data-theme') === 'dark'
  const [dark, setDark] = useState(read)
  useEffect(() => {
    const observer = new MutationObserver(() => setDark(read()))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => observer.disconnect()
  }, [])
  return dark
}

/**
 * Break the line where readings stop (Nutify or the UPS was offline) instead of
 * drawing a straight line across the gap. A gap is anything longer than five
 * typical intervals, and at least ten minutes.
 */
function withGaps(points: Array<[number, number]>): Array<{ x: number; y: number | null }> {
  if (points.length < 3) return points.map(([x, y]) => ({ x, y }))
  const steps = points.slice(1).map(([x], index) => x - points[index][0]).sort((a, b) => a - b)
  const typical = steps[Math.floor(steps.length / 2)] || 60_000
  const limit = Math.max(typical * 5, 10 * 60_000)
  const out: Array<{ x: number; y: number | null }> = []
  points.forEach(([x, y], index) => {
    if (index > 0 && x - points[index - 1][0] > limit) out.push({ x: points[index - 1][0] + 1, y: null })
    out.push({ x, y })
  })
  return out
}

function latestValue(points: Array<[number, number]>): number | null {
  return points.length ? points[points.length - 1][1] : null
}

function TrendChart({
  history,
  metric,
  colors,
  window: range,
}: {
  history: FleetHistory
  metric: (typeof CHARTS)[number]
  colors: Map<number, string>
  window: FleetHistoryWindow
}) {
  const units = useMemo(
    () => history.units.filter((unit) => unit.metrics[metric.key].length > 0),
    [history, metric.key],
  )
  const series = useMemo(
    () =>
      units.map((unit) => ({
        name: unit.name,
        data: withGaps(unit.metrics[metric.key]),
      })),
    [units, metric.key],
  )
  const options = useMemo(
    () => ({
      chart: {
        type: 'line',
        height: '100%',
        toolbar: { show: false },
        zoom: { enabled: false },
        animations: { enabled: false },
        fontFamily: 'inherit',
      },
      colors: units.map((unit) => colors.get(unit.id) ?? SERIES_OVERFLOW),
      stroke: { width: 2, curve: 'straight' },
      markers: { size: 0, hover: { size: 5 } },
      dataLabels: { enabled: false },
      // The header row above the chart is the legend (swatch, name, latest value).
      legend: { show: false },
      xaxis: {
        type: 'datetime',
        min: history.start,
        max: history.end,
        labels: { datetimeUTC: false, hideOverlappingLabels: true },
        tooltip: { enabled: false },
      },
      yaxis: {
        min: metric.min,
        max: metric.max,
        forceNiceScale: true,
        decimalsInFloat: metric.digits,
        labels: { formatter: (value: number) => (value == null ? '' : `${value.toFixed(metric.digits)} ${metric.unit}`) },
      },
      tooltip: {
        shared: true,
        intersect: false,
        x: { format: range === '7d' ? 'ddd dd MMM HH:mm' : 'HH:mm' },
        y: { formatter: (value: number) => (value == null ? '--' : `${value.toFixed(metric.digits)} ${metric.unit}`) },
      },
      grid: { strokeDashArray: 3, padding: { left: 4, right: 8 } },
      noData: { text: 'No readings in this window' },
    }),
    [units, colors, history.start, history.end, metric, range],
  )

  return (
    <article className="chart_card fleet_trend_card">
      <header className="fleet_trend_head">
        <h3>
          <i className={`fas ${metric.icon}`} aria-hidden="true" /> {metric.title}
        </h3>
        <dl className="fleet_trend_now" aria-label={`Latest ${metric.title.toLowerCase()} per UPS`}>
          {units.map((unit) => {
            const value = latestValue(unit.metrics[metric.key])
            return (
              <div key={unit.id}>
                <dt>
                  <span className="fleet_trend_swatch" style={{ background: colors.get(unit.id) ?? SERIES_OVERFLOW }} />
                  {unit.name}
                </dt>
                <dd>{value == null ? '--' : `${value.toFixed(metric.digits)} ${metric.unit}`}</dd>
              </div>
            )
          })}
        </dl>
      </header>
      {units.length === 0 ? (
        <p className="fleet_muted fleet_trend_empty">No {metric.title.toLowerCase()} readings in this window.</p>
      ) : (
        <div className="chart_container fleet_trend_chart">
          <LegacyApexChart options={options} series={series} style={{ height: '100%', width: '100%' }} />
        </div>
      )}
    </article>
  )
}

export function FleetTrends() {
  const [range, setRange] = useState<FleetHistoryWindow>(readStoredWindow)
  const dark = useDarkMode()
  const query = useQuery({
    queryKey: ['fleet', 'history', range],
    queryFn: () => getFleetHistory(range),
    refetchInterval: REFRESH_MS[range],
    refetchIntervalInBackground: false,
    placeholderData: (previous) => previous,
  })

  const chooseRange = (next: FleetHistoryWindow) => {
    setRange(next)
    try {
      window.localStorage.setItem(WINDOW_STORAGE_KEY, next)
    } catch {
      // storage unavailable
    }
  }

  // Colour by the UPS's place in the list (sorted by id), so it never changes
  // when a UPS has no data in the chosen window.
  const colors = useMemo(() => {
    const palette = dark ? SERIES_DARK : SERIES_LIGHT
    const ids = [...(query.data?.units ?? [])].map((unit) => unit.id).sort((a, b) => a - b)
    return new Map(ids.map((id, index) => [id, palette[index] ?? SERIES_OVERFLOW]))
  }, [query.data, dark])

  return (
    <section className="fleet_trends" aria-labelledby="fleet-trends-title">
      <div className="fleet_section_head fleet_trends_head">
        <h2 id="fleet-trends-title">
          <i className="fas fa-chart-line" aria-hidden="true" /> Trends per UPS
        </h2>
        <div className="fleet_range" role="group" aria-label="Time range">
          {FLEET_HISTORY_WINDOWS.map((value) => (
            <button
              key={value}
              type="button"
              className={`fleet_range_btn${value === range ? ' is-active' : ''}`}
              aria-pressed={value === range}
              onClick={() => chooseRange(value)}
            >
              {WINDOW_LABEL[value]}
            </button>
          ))}
        </div>
      </div>

      {query.isError ? (
        <div className="options_alert options_alert_danger">
          Couldn't load the trends. {query.error instanceof Error ? query.error.message : ''}
        </div>
      ) : null}
      {!query.data && query.isLoading ? (
        <p className="fleet_muted">
          <i className="fas fa-circle-notch fa-spin" aria-hidden="true" /> Loading trends…
        </p>
      ) : null}

      {query.data ? (
        <div className="fleet_trend_grid">
          {CHARTS.map((metric) => (
            <TrendChart key={`${metric.key}-${dark ? 'd' : 'l'}`} history={query.data} metric={metric} colors={colors} window={range} />
          ))}
        </div>
      ) : null}
    </section>
  )
}
