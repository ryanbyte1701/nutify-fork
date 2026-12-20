/**
 * Mainrealtimechart.
 *
 * Frontend module used by Nutify React UI flows and state management.
 */

import { useEffect, useRef } from 'react'

import { destroyChartSafely } from '../../lib/charts/safeChartDestroy'
import {
  REALTIME_FRAME_RATE,
  pauseRealtimeWhenHidden,
  resolveChartPixelRatio,
  resolveRealtimeDelayMs,
  resolveRealtimeRefreshMs,
} from '../../lib/charts/realtimePerformance'
import { applyChartJsTheme, resolveChartTheme, watchChartTheme } from '../../lib/charts/theme'
import { getMainHistory } from '../../lib/api/ups'
import { clamp, toNumber } from './mainPageSupport'

type ChartPoint = {
  x: number
  y: number | null
}

type ChartDataset = {
  data: ChartPoint[]
}

type ChartContext = {
  data: {
    datasets: ChartDataset[]
  }
}

type ChartConstructor = new (
  context: CanvasRenderingContext2D,
  config: Record<string, unknown>,
) => {
  destroy: () => void
}

declare global {
  interface Window {
    Chart?: ChartConstructor
  }
}

const SCRIPT_BASE = `${import.meta.env.BASE_URL}vendor/chartjs/`
const SCRIPT_PATHS = [
  `${SCRIPT_BASE}luxon.min.js`,
  `${SCRIPT_BASE}chart.min.js`,
  `${SCRIPT_BASE}chartjs-adapter-luxon.min.js`,
  `${SCRIPT_BASE}chartjs-plugin-streaming.min.js`,
]

let chartLoaderPromise: Promise<void> | null = null

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms)
  })
}

function findExistingScript(source: string): HTMLScriptElement | null {
  const tagged = document.querySelector(`script[data-legacy-chartjs-src="${source}"]`) as HTMLScriptElement | null
  if (tagged) {
    return tagged
  }

  const sourcePath = new URL(source, window.location.origin).pathname
  const scripts = Array.from(document.querySelectorAll('script[src]')) as HTMLScriptElement[]
  return (
    scripts.find((script) => {
      try {
        return new URL(script.src, window.location.origin).pathname === sourcePath
      } catch {
        return script.src.endsWith(source)
      }
    }) ?? null
  )
}

function loadScriptSequentially(source: string): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const existing = findExistingScript(source)
    if (existing) {
      const existingReadyState = (existing as HTMLScriptElement & { readyState?: string }).readyState
      if (existing.dataset.loaded === 'true' || existingReadyState === 'complete') {
        existing.dataset.loaded = 'true'
        resolve()
        return
      }
      existing.addEventListener('load', () => resolve(), { once: true })
      existing.addEventListener('error', () => reject(new Error(`Failed to load ${source}`)), { once: true })
      return
    }

    const script = document.createElement('script')
    script.src = source
    script.async = false
    script.dataset.legacyChartjsSrc = source
    script.onload = () => {
      script.dataset.loaded = 'true'
      resolve()
    }
    script.onerror = () => reject(new Error(`Failed to load ${source}`))
    document.head.appendChild(script)
  })
}

function hasStreamingPluginLoaded(): boolean {
  const chart = window.Chart as unknown as {
    defaults?: { plugins?: Record<string, unknown> }
    registry?: { getScale?: (name: string) => unknown }
  }

  if (!chart) {
    return false
  }

  if (chart.defaults?.plugins && 'streaming' in chart.defaults.plugins) {
    return true
  }

  try {
    return Boolean(chart.registry?.getScale?.('realtime'))
  } catch {
    return false
  }
}

function ensureChartJsLoaded(): Promise<void> {
  if (typeof window === 'undefined') {
    return Promise.resolve()
  }
  if (chartLoaderPromise) {
    return chartLoaderPromise
  }

  chartLoaderPromise = SCRIPT_PATHS.reduce(
    (promise, source) => promise.then(() => loadScriptSequentially(source)),
    Promise.resolve(),
  ).then(() => {
    if (!window.Chart || !hasStreamingPluginLoaded()) {
      throw new Error('Chart.js streaming plugin is not ready')
    }
  })
  return chartLoaderPromise
}

export const CHART_WINDOW_OPTIONS = [
  { label: '1m', ms: 60_000 },
  { label: '5m', ms: 5 * 60_000 },
  { label: '15m', ms: 15 * 60_000 },
  { label: '1h', ms: 60 * 60_000 },
] as const

type MainRealtimeChartProps = {
  latestData: Record<string, unknown>
  /** Epoch ms of the most recent real snapshot (0 when none has arrived yet). */
  latestAt: number
  pollingIntervalMs: number
  targetId: number | null
  windowMs: number
}

function readPower(payload: Record<string, unknown>): number | null {
  const value = toNumber(payload.ups_realpower ?? payload.ups_power)
  return value !== null && value >= 0 ? value : null
}

function readLoad(payload: Record<string, unknown>): number | null {
  const value = toNumber(payload.ups_load)
  return value !== null ? clamp(value, 0, 100) : null
}

/**
 * Live power/load chart.
 *
 * Only ever plots real readings: the window is seeded from stored history for
 * the selected UPS, then extended with each new realtime snapshot. When data
 * stops arriving the line breaks instead of being filled with invented values.
 */
export function MainRealtimeChart({ latestData, latestAt, pollingIntervalMs, targetId, windowMs }: MainRealtimeChartProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const chartRef = useRef<{ destroy: () => void; update?: (mode?: string) => void } | null>(null)
  const latestDataRef = useRef<Record<string, unknown>>(latestData)
  const latestAtRef = useRef<number>(latestAt)
  const lastPushedAtRef = useRef<number>(0)
  const gapMarkedRef = useRef<boolean>(false)

  useEffect(() => {
    latestDataRef.current = latestData
    latestAtRef.current = latestAt
  }, [latestData, latestAt])

  useEffect(() => {
    let disposed = false
    let unwatchTheme = () => {}

    const mountChart = async () => {
      let loaded = false
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          await ensureChartJsLoaded()
          loaded = true
          break
        } catch {
          chartLoaderPromise = null
          if (attempt < 2) {
            await sleep(120)
          }
        }
      }

      if (!loaded || disposed || !canvasRef.current || !window.Chart) {
        return
      }

      // Seed with stored history (minute averages) for this UPS only.
      const now = Date.now()
      let seedPower: ChartPoint[] = []
      let seedLoad: ChartPoint[] = []
      if (windowMs > 60_000) {
        try {
          const rows = Math.min(240, Math.ceil(windowMs / 60_000) + 2)
          const history = await getMainHistory(targetId, rows)
          const cutoff = now - windowMs
          seedPower = history.realPower.filter((p) => p.timestamp >= cutoff).map((p) => ({ x: p.timestamp, y: p.value }))
          seedLoad = history.systemLoad.filter((p) => p.timestamp >= cutoff).map((p) => ({ x: p.timestamp, y: clamp(p.value, 0, 100) }))
        } catch {
          // History is optional; the chart fills from live data.
        }
      }
      if (disposed || !canvasRef.current) {
        return
      }

      const context = canvasRef.current.getContext('2d')
      if (!context) {
        return
      }

      const refreshMs = resolveRealtimeRefreshMs(pollingIntervalMs)
      const staleAfterMs = Math.max(15_000, pollingIntervalMs * 4)
      lastPushedAtRef.current = 0
      gapMarkedRef.current = false

      const powerGradient = context.createLinearGradient(0, 0, 0, 300)
      powerGradient.addColorStop(0, 'rgba(0, 200, 83, 0.28)')
      powerGradient.addColorStop(1, 'rgba(0, 200, 83, 0.0)')
      const theme = resolveChartTheme()

      const onRefresh = (chart: ChartContext) => {
        if (!chart?.data?.datasets) {
          return
        }
        const sampleAt = latestAtRef.current
        const nowMs = Date.now()

        if (sampleAt > 0 && sampleAt !== lastPushedAtRef.current) {
          const payload = latestDataRef.current
          const x = Math.min(sampleAt, nowMs)
          chart.data.datasets[0].data.push({ x, y: readPower(payload) })
          chart.data.datasets[1].data.push({ x, y: readLoad(payload) })
          lastPushedAtRef.current = sampleAt
          gapMarkedRef.current = false
        } else if (sampleAt > 0 && !gapMarkedRef.current && nowMs - sampleAt > staleAfterMs) {
          // No fresh data: break the line rather than drawing a flat lie.
          chart.data.datasets[0].data.push({ x: nowMs, y: null })
          chart.data.datasets[1].data.push({ x: nowMs, y: null })
          gapMarkedRef.current = true
        }
      }

      const chart = new window.Chart(context, {
        type: 'line',
        data: {
          datasets: [
            {
              label: 'Real Power',
              yAxisID: 'y',
              backgroundColor: powerGradient,
              borderColor: '#00c853',
              borderWidth: 2.25,
              data: seedPower,
              pointRadius: 0,
              pointHitRadius: 8,
              tension: 0.3,
              fill: true,
              spanGaps: false,
              cubicInterpolationMode: 'monotone',
            },
            {
              label: 'System Load',
              yAxisID: 'yLoad',
              backgroundColor: 'rgba(255, 105, 180, 0.15)',
              borderColor: '#FF69B4',
              borderWidth: 2,
              data: seedLoad,
              pointRadius: 0,
              pointHitRadius: 8,
              tension: 0.3,
              fill: false,
              spanGaps: false,
              cubicInterpolationMode: 'monotone',
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          devicePixelRatio: resolveChartPixelRatio(),
          normalized: true,
          animation: false,
          plugins: {
            legend: {
              position: 'top',
              labels: {
                color: theme.textColor,
                padding: 12,
                boxWidth: 14,
              },
            },
            tooltip: {
              backgroundColor: theme.tooltipBackground,
              titleColor: theme.tooltipTextColor,
              bodyColor: theme.tooltipTextColor,
              callbacks: {
                label: (tooltipItem: { dataset: { label?: string }; parsed: { y: number | null } }) => {
                  const label = tooltipItem.dataset.label ?? ''
                  const y = tooltipItem.parsed.y
                  if (y === null || y === undefined) {
                    return `${label}: no data`
                  }
                  return label === 'System Load' ? `${label}: ${y.toFixed(1)} %` : `${label}: ${y.toFixed(1)} W`
                },
              },
            },
          },
          scales: {
            x: {
              type: 'realtime',
              realtime: {
                duration: windowMs,
                refresh: refreshMs,
                delay: resolveRealtimeDelayMs(refreshMs),
                frameRate: REALTIME_FRAME_RATE,
                pause: pauseRealtimeWhenHidden,
                ttl: windowMs + 60_000,
                onRefresh,
              },
              time: {
                displayFormats: {
                  second: 'HH:mm:ss',
                  minute: 'HH:mm',
                  hour: 'HH:mm',
                },
                tooltipFormat: 'HH:mm:ss',
              },
              grid: { display: false, color: theme.gridColor },
              ticks: { maxRotation: 0, autoSkip: true, autoSkipPadding: 24, color: theme.mutedTextColor },
            },
            y: {
              position: 'left',
              beginAtZero: true,
              suggestedMax: 50,
              grace: '15%',
              grid: { display: true, color: theme.gridColor },
              ticks: { color: '#00c853', maxTicksLimit: 6 },
              title: { display: true, text: 'Power (W)', color: theme.textColor },
            },
            yLoad: {
              position: 'right',
              min: 0,
              max: 100,
              grid: { display: false, drawOnChartArea: false },
              ticks: { color: '#FF69B4', maxTicksLimit: 6, callback: (value: number) => `${value}%` },
              title: { display: true, text: 'Load (%)', color: theme.textColor },
            },
          },
          interaction: {
            intersect: false,
            mode: 'index',
          },
        },
      })

      chartRef.current = chart
      applyChartJsTheme(chart, { preserveTickColors: ['y', 'yLoad'] })
      unwatchTheme = watchChartTheme(() => applyChartJsTheme(chart, { preserveTickColors: ['y', 'yLoad'] }))
    }

    void mountChart()

    return () => {
      disposed = true
      unwatchTheme()
      const chart = chartRef.current
      chartRef.current = null
      destroyChartSafely(chart, 'MainRealtimeChart')
    }
  }, [pollingIntervalMs, targetId, windowMs])

  return <canvas ref={canvasRef} />
}
