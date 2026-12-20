/**
 * Energy period comparisons (#183).
 *
 * Today/week/month/year versus the previous period plus a 12 month or
 * 30 day bar chart (kWh and cost), from GET /api/energy/comparisons.
 */

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { LegacyApexChart } from '../../components/LegacyApexChart'
import '../../design-system/energy-extra.css'
import {
  getEnergyComparisons,
  type ComparisonBucket,
  type ComparisonPeriod,
  type ComparisonValue,
} from './energyRatesApi'

type Props = {
  targetId: number | null
  currencySymbol: string
}

const PERIOD_KEYS = ['day', 'week', 'month', 'year'] as const
const NO_DATA = 'No data'

function formatKwh(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return NO_DATA
  if (value >= 1000) return `${(value / 1000).toFixed(2)} MWh`
  return `${value.toFixed(value >= 100 ? 1 : 2)} kWh`
}

function formatCost(value: number | null, symbol: string): string {
  if (value === null || !Number.isFinite(value)) return NO_DATA
  return `${symbol}${value.toFixed(2)}`
}

function DeltaBadge({ value, previousLabel }: { value: number | null; previousLabel: string }) {
  if (value === null || !Number.isFinite(value)) {
    return (
      <span className="energy_delta" title={`No ${previousLabel.toLowerCase()} data to compare`}>
        —
      </span>
    )
  }
  const tone = value > 0.05 ? 'up' : value < -0.05 ? 'down' : 'flat'
  const icon = tone === 'up' ? 'fa-arrow-up' : tone === 'down' ? 'fa-arrow-down' : 'fa-equals'
  const sign = value > 0 ? '+' : ''
  return (
    <span
      className={`energy_delta${tone === 'flat' ? '' : ` energy_delta--${tone}`}`}
      title={`Compared with ${previousLabel.toLowerCase()} up to the same point in time`}
    >
      <i className={`fas ${icon}`} aria-hidden="true" />
      {sign}
      {value.toFixed(1)}%
      <span className="sr-only">{tone === 'up' ? ' more' : tone === 'down' ? ' less' : ' unchanged'}</span>
    </span>
  )
}

function previousText(value: ComparisonValue, symbol: string): string {
  if (value.energy_kwh === null) return NO_DATA
  return `${formatKwh(value.energy_kwh)} · ${formatCost(value.cost, symbol)}`
}

function ComparisonCard({ period, symbol }: { period: ComparisonPeriod; symbol: string }) {
  const { current } = period
  return (
    <article className="chart_card energy_compare__card">
      <h3 className="energy_compare__title">
        {period.label}
        <small>vs {period.previous_label.toLowerCase()}</small>
      </h3>
      <div className="energy_compare__row">
        <span className="energy_compare__metric">Energy</span>
        <span className={`energy_compare__value${current.energy_kwh === null ? ' energy_compare__value--nodata' : ''}`}>
          {formatKwh(current.energy_kwh)}
        </span>
        <DeltaBadge value={period.change_pct.energy} previousLabel={period.previous_label} />
      </div>
      <div className="energy_compare__row">
        <span className="energy_compare__metric">Cost</span>
        <span className={`energy_compare__value${current.cost === null ? ' energy_compare__value--nodata' : ''}`}>
          {formatCost(current.cost, symbol)}
        </span>
        <DeltaBadge value={period.change_pct.cost} previousLabel={period.previous_label} />
        <div className="energy_compare__prev">
          <span>{period.previous_label}</span>
          <span>{previousText(period.previous, symbol)}</span>
        </div>
        <div className="energy_compare__prev">
          <span>Same point</span>
          <span>{previousText(period.previous_to_date, symbol)}</span>
        </div>
      </div>
    </article>
  )
}

function buildHistoryOptions(buckets: ComparisonBucket[], symbol: string): Record<string, unknown> {
  return {
    chart: { type: 'bar', height: '100%', toolbar: { show: false }, animations: { enabled: false } },
    plotOptions: { bar: { columnWidth: buckets.length > 15 ? '70%' : '55%', borderRadius: 3 } },
    dataLabels: { enabled: false },
    colors: ['#00A0FF', '#F59E0B'],
    stroke: { show: true, width: 1, colors: ['transparent'] },
    xaxis: {
      // Short ticks ("Jan", "19") keep phones readable; the tooltip shows the full label.
      categories: buckets.map((bucket) => bucket.label.split(' ')[0]),
      labels: { rotate: 0, hideOverlappingLabels: true },
      tickAmount: buckets.length > 15 ? 10 : undefined,
    },
    yaxis: [
      {
        seriesName: 'Energy',
        min: 0,
        forceNiceScale: true,
        title: { text: 'kWh' },
        labels: { formatter: (value: number) => (Number.isFinite(value) ? value.toFixed(value >= 10 ? 0 : value >= 1 ? 1 : value >= 0.1 ? 2 : 3) : '') },
      },
      {
        seriesName: 'Cost',
        opposite: true,
        min: 0,
        forceNiceScale: true,
        title: { text: `Cost (${symbol})` },
        labels: { formatter: (value: number) => (Number.isFinite(value) ? value.toFixed(2) : '') },
      },
    ],
    legend: { show: true, position: 'top' },
    grid: { show: false },
    tooltip: {
      shared: true,
      intersect: false,
      x: {
        formatter: (_value: unknown, context?: { dataPointIndex?: number }) =>
          buckets[context?.dataPointIndex ?? -1]?.label ?? '',
      },
      y: {
        formatter: (value: number | null, context?: { seriesIndex?: number }) => {
          if (value === null || value === undefined || !Number.isFinite(value)) return NO_DATA
          return context?.seriesIndex === 1 ? formatCost(value, symbol) : formatKwh(value)
        },
      },
    },
    noData: { text: NO_DATA },
  }
}

export function EnergyComparisons({ targetId, currencySymbol }: Props) {
  const [range, setRange] = useState<'monthly' | 'daily'>('monthly')
  const { data, isLoading, isError } = useQuery({
    queryKey: ['energy', 'comparisons', targetId],
    queryFn: () => getEnergyComparisons(targetId),
    staleTime: 30_000,
    refetchInterval: 120_000,
  })

  const symbol = data?.currency_symbol || currencySymbol
  const buckets = useMemo(() => (data ? data[range] ?? [] : []), [data, range])
  const hasHistory = buckets.some((bucket) => bucket.energy_kwh !== null)
  const series = useMemo(
    () => [
      { name: 'Energy', type: 'bar', data: buckets.map((bucket) => bucket.energy_kwh) },
      { name: 'Cost', type: 'bar', data: buckets.map((bucket) => bucket.cost) },
    ],
    [buckets],
  )
  const options = useMemo(() => buildHistoryOptions(buckets, symbol), [buckets, symbol])

  if (isLoading) {
    return null
  }
  if (isError || !data || !data.success) {
    return (
      <section className="energy_compare" aria-label="Energy comparisons">
        <p className="card_subtitle">{data?.error || 'Energy comparisons are unavailable right now.'}</p>
      </section>
    )
  }

  return (
    <section className="energy_compare" aria-label="Energy comparisons">
      <div className="energy_compare__grid">
        {PERIOD_KEYS.map((key) => {
          const period = data.periods[key]
          return period ? <ComparisonCard key={key} period={period} symbol={symbol} /> : null
        })}
      </div>

      <article className="chart_card energy_compare__charts">
        <div className="chart_header">
          <h2>{range === 'monthly' ? 'Last 12 months' : 'Last 30 days'}</h2>
          <div className="energy_compare__toggle" role="group" aria-label="History range">
            <button
              type="button"
              className={`tou_chip${range === 'monthly' ? ' tou_chip--active' : ''}`}
              aria-pressed={range === 'monthly'}
              onClick={() => setRange('monthly')}
            >
              12 months
            </button>
            <button
              type="button"
              className={`tou_chip${range === 'daily' ? ' tou_chip--active' : ''}`}
              aria-pressed={range === 'daily'}
              onClick={() => setRange('daily')}
            >
              30 days
            </button>
          </div>
        </div>
        {hasHistory ? (
          <div className="chart_container" style={{ height: '320px' }}>
            <LegacyApexChart key={range} options={options} series={series} style={{ height: '100%', width: '100%' }} />
          </div>
        ) : (
          <p className="card_subtitle">No energy history for this UPS in this range yet.</p>
        )}
      </article>
    </section>
  )
}
