/**
 * Fleet overview: the main page when more than one UPS is monitored.
 *
 * One screen with every UPS, the fleet totals, every active warning or alarm
 * (computed server-side by /api/fleet/overview) and the latest events.
 */

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'

import { getFleetOverview, type FleetAlert, type FleetUnit } from '../../lib/api/fleet'
import { setActiveTarget } from '../../lib/api/multiNut'
import { useAppStore } from '../../store/appStore'
import { FleetTrends } from './FleetTrends'
import './fleet.css'

const REFRESH_MS = 5_000

function formatRuntime(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '--'
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
  if (minutes >= 1) return `${minutes} min`
  return `${total}s`
}

function formatNumber(value: number | null | undefined, unit: string, digits = 0): string {
  if (value == null || !Number.isFinite(value)) return '--'
  return `${value.toFixed(digits)}${unit}`
}

function formatAgo(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return 'never'
  if (seconds < 10) return 'just now'
  if (seconds < 90) return `${Math.round(seconds)}s ago`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h ago`
  return `${Math.round(seconds / 86400)} d ago`
}

function agoFromIso(iso: string | null | undefined, now: number): string {
  if (!iso) return ''
  const time = Date.parse(iso.endsWith('Z') || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`)
  return Number.isFinite(time) ? formatAgo((now - time) / 1000) : ''
}

function fullTime(iso: string | null | undefined): string {
  if (!iso) return ''
  const time = Date.parse(iso.endsWith('Z') || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`)
  return Number.isFinite(time) ? new Date(time).toLocaleString() : iso
}

const STATE_LABEL: Record<FleetUnit['state'], string> = {
  ok: 'Healthy',
  warning: 'Warning',
  alarm: 'Alarm',
  offline: 'Offline',
}

const SEVERITY_ICON: Record<FleetAlert['severity'], string> = {
  alarm: 'fa-exclamation-circle',
  warning: 'fa-exclamation-triangle',
  info: 'fa-info-circle',
}

function statusText(unit: FleetUnit): string {
  if (unit.offline) return 'No connection'
  const flags = String(unit.status ?? '').toUpperCase().split(/\s+/)
  if (flags.includes('OB')) return 'On battery'
  if (flags.includes('OL')) return flags.includes('CHRG') ? 'Online, charging' : 'Online'
  return unit.status || 'Unknown'
}

function Meter({ value, warnBelow, warnAbove }: { value: number | null | undefined; warnBelow?: number; warnAbove?: number }) {
  if (value == null || !Number.isFinite(value)) {
    return <div className="fleet_meter" aria-hidden="true" />
  }
  const pct = Math.max(0, Math.min(100, value))
  let tone = 'good'
  if ((warnBelow != null && pct <= warnBelow) || (warnAbove != null && pct >= warnAbove)) tone = 'warn'
  if ((warnBelow != null && pct <= warnBelow / 2) || (warnAbove != null && pct >= 95)) tone = 'bad'
  return (
    <div className="fleet_meter" aria-hidden="true">
      <span className={`fleet_meter_fill is-${tone}`} style={{ width: `${pct}%` }} />
    </div>
  )
}

export function FleetPage() {
  const [openingId, setOpeningId] = useState<number | null>(null)
  const navigate = useNavigate()
  const setActiveTargetId = useAppStore((state) => state.setActiveTargetId)
  const { data, error, isLoading, refetch, isFetching, dataUpdatedAt } = useQuery({
    queryKey: ['fleet', 'overview'],
    queryFn: getFleetOverview,
    refetchInterval: REFRESH_MS,
    refetchIntervalInBackground: false,
  })

  async function openUnit(id: number) {
    try {
      setOpeningId(id)
      await setActiveTarget(id)
      setActiveTargetId(id)
      navigate('/ups')
    } catch {
      // Stay on the overview if the switch was rejected.
    } finally {
      setOpeningId(null)
    }
  }

  const now = dataUpdatedAt || Date.now()

  if (isLoading) {
    return (
      <section className="page fleet_page">
        <div className="fleet_empty"><i className="fas fa-circle-notch fa-spin" aria-hidden="true" /> Loading all UPS units…</div>
      </section>
    )
  }

  if (error || !data) {
    return (
      <section className="page fleet_page">
        <div className="fleet_banner is-alarm" role="alert">
          <i className="fas fa-exclamation-circle" aria-hidden="true" />
          <div><strong>Couldn't load the overview.</strong> <span>{error instanceof Error ? error.message : 'Unknown error'}</span></div>
          <button type="button" className="options_btn" onClick={() => void refetch()}>Try again</button>
        </div>
      </section>
    )
  }

  const { totals, alerts, units, events } = data
  const online = totals.units - totals.offline
  const actionable = alerts.filter((alert) => alert.severity !== 'info')
  const bannerTone = totals.alarms > 0 || totals.offline > 0 ? 'alarm' : totals.warnings > 0 ? 'warning' : 'ok'
  const bannerText =
    bannerTone === 'ok'
      ? units.length === 0
        ? 'No UPS configured yet'
        : `All ${totals.units} UPS ${totals.units === 1 ? 'unit is' : 'units are'} healthy`
      : [
          totals.alarms ? `${totals.alarms} alarm${totals.alarms === 1 ? '' : 's'}` : '',
          totals.warnings ? `${totals.warnings} warning${totals.warnings === 1 ? '' : 's'}` : '',
        ]
          .filter(Boolean)
          .join(' and ') + ' need attention'

  const capacityPct =
    totals.total_power_w != null && totals.total_capacity_w ? (totals.total_power_w / totals.total_capacity_w) * 100 : null

  return (
    <section className="page fleet_page">
      <div className="page_header">
        <div className="page_title">
          <h1>Overview</h1>
          <p className="page_subtitle">
            Every UPS at a glance · updates every {REFRESH_MS / 1000}s
          </p>
        </div>
        <div className="page_actions fleet_actions">
          <Link className="options_btn" to="/multi-ups">
            <i className="fas fa-table" aria-hidden="true" /> Details table
          </Link>
          <button className="options_btn options_btn_primary" type="button" onClick={() => void refetch()} disabled={isFetching}>
            <i className={`fas fa-sync${isFetching ? ' fa-spin' : ''}`} aria-hidden="true" /> Refresh
          </button>
        </div>
      </div>

      <div className={`fleet_banner is-${bannerTone}`} role={bannerTone === 'alarm' ? 'alert' : 'status'}>
        <i
          className={`fas ${bannerTone === 'ok' ? 'fa-check-circle' : bannerTone === 'warning' ? 'fa-exclamation-triangle' : 'fa-exclamation-circle'}`}
          aria-hidden="true"
        />
        <strong>{bannerText}</strong>
      </div>

      <div className="stats_grid fleet_totals">
        <div className="stat_card">
          <div className="stat-icon"><i className="fas fa-server" aria-hidden="true" /></div>
          <div className="stat-content">
            <div className="stat-header"><span className="stat-label">Online</span></div>
            <span className="stat-value">{online} / {totals.units}</span>
            {totals.offline > 0 ? <span className="fleet_stat_note is-bad">{totals.offline} offline</span> : null}
          </div>
        </div>
        <div className="stat_card">
          <div className="stat-icon"><i className="fas fa-car-battery" aria-hidden="true" /></div>
          <div className="stat-content">
            <div className="stat-header"><span className="stat-label">On battery</span></div>
            <span className="stat-value">{totals.on_battery}</span>
          </div>
        </div>
        <div className="stat_card">
          <div className="stat-icon"><i className="fas fa-bell" aria-hidden="true" /></div>
          <div className="stat-content">
            <div className="stat-header"><span className="stat-label">Alarms · warnings</span></div>
            <span className="stat-value">{totals.alarms} · {totals.warnings}</span>
          </div>
        </div>
        <div className="stat_card">
          <div className="stat-icon"><i className="fas fa-bolt" aria-hidden="true" /></div>
          <div className="stat-content">
            <div className="stat-header"><span className="stat-label">Total power</span></div>
            <span className="stat-value">{formatNumber(totals.total_power_w, ' W')}</span>
            {capacityPct != null ? <span className="fleet_stat_note">{capacityPct.toFixed(0)}% of {formatNumber(totals.total_capacity_w, ' W')}</span> : null}
          </div>
        </div>
        <div className="stat_card">
          <div className="stat-icon"><i className="fas fa-hourglass-half" aria-hidden="true" /></div>
          <div className="stat-content">
            <div className="stat-header"><span className="stat-label">Shortest runtime</span></div>
            <span className="stat-value">{formatRuntime(totals.lowest_runtime_s)}</span>
          </div>
        </div>
      </div>

      {actionable.length > 0 ? (
        <section className="chart_card fleet_alerts" aria-labelledby="fleet-alerts-title">
          <div className="fleet_section_head">
            <h2 id="fleet-alerts-title"><i className="fas fa-bell" aria-hidden="true" /> Active warnings and alarms</h2>
          </div>
          <ul className="fleet_alert_list">
            {actionable.map((alert, index) => (
              <li key={`${alert.target_id}-${alert.code}-${index}`} className={`fleet_alert is-${alert.severity}`}>
                <i className={`fas ${SEVERITY_ICON[alert.severity]}`} aria-hidden="true" />
                <div className="fleet_alert_text">
                  <strong>{alert.target_name || `UPS ${alert.target_id}`}</strong>
                  <span>{alert.message}{alert.detail ? ` · ${alert.detail}` : ''}</span>
                </div>
                {alert.target_id ? (
                  <button type="button" className="options_btn fleet_alert_open" onClick={() => void openUnit(alert.target_id!)}>
                    Open
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <div className="fleet_grid">
        {units.map((unit) => (
          <article key={unit.id} className={`chart_card fleet_unit is-${unit.state}`}>
            <header className="fleet_unit_head">
              <div className="fleet_unit_title">
                <h3>{unit.name || unit.ups_name || `UPS ${unit.id}`}</h3>
                <span className="fleet_unit_sub">
                  {[unit.ups_name && unit.host ? `${unit.ups_name}@${unit.host}` : unit.host, unit.location].filter(Boolean).join(' · ')}
                </span>
              </div>
              <span className={`fleet_chip is-${unit.state}`}>{STATE_LABEL[unit.state]}</span>
            </header>

            <div className="fleet_status_line">
              <span>{statusText(unit)}</span>
              {unit.stale ? <span className="fleet_tag is-bad">Stale</span> : null}
              {unit.recovery_running ? <span className="fleet_tag">Recovering…</span> : null}
              {unit.recovery_enabled && !unit.recovery_running ? <span className="fleet_tag is-muted" title="Stale-data auto-recovery is on">Auto-recovery</span> : null}
            </div>

            {unit.offline ? (
              <p className="fleet_offline_reason">{unit.offline_reason || 'Nutify cannot reach this NUT server.'}</p>
            ) : (
              <dl className="fleet_metrics">
                <div className="fleet_metric fleet_metric_wide">
                  <dt>Battery</dt>
                  <dd>{formatNumber(unit.battery_charge, '%')}</dd>
                  <Meter value={unit.battery_charge} warnBelow={40} />
                </div>
                <div className="fleet_metric fleet_metric_wide">
                  <dt>Load</dt>
                  <dd>{formatNumber(unit.ups_load, '%')}</dd>
                  <Meter value={unit.ups_load} warnAbove={80} />
                </div>
                <div className="fleet_metric">
                  <dt>Runtime</dt>
                  <dd>{formatRuntime(unit.battery_runtime)}</dd>
                </div>
                <div className="fleet_metric">
                  <dt>Power</dt>
                  <dd>{formatNumber(unit.ups_realpower, ' W')}</dd>
                </div>
                <div className="fleet_metric">
                  <dt>Input</dt>
                  <dd>{formatNumber(unit.input_voltage, ' V')}</dd>
                </div>
                <div className="fleet_metric">
                  <dt>Output</dt>
                  <dd>{formatNumber(unit.output_voltage, ' V')}</dd>
                </div>
              </dl>
            )}

            {unit.alerts.filter((alert) => alert.severity !== 'info').length > 0 ? (
              <ul className="fleet_unit_alerts">
                {unit.alerts
                  .filter((alert) => alert.severity !== 'info')
                  .map((alert) => (
                    <li key={alert.code} className={`is-${alert.severity}`}>
                      <i className={`fas ${SEVERITY_ICON[alert.severity]}`} aria-hidden="true" /> {alert.message}
                    </li>
                  ))}
              </ul>
            ) : null}

            <footer className="fleet_unit_foot">
              <span title={fullTime(unit.last_update)}>Updated {formatAgo(unit.age_seconds)}</span>
              <button type="button" className="options_btn options_btn_primary" disabled={openingId === unit.id} onClick={() => void openUnit(unit.id)}>
                {openingId === unit.id ? 'Opening…' : 'Dashboard'} <i className="fas fa-arrow-right" aria-hidden="true" />
              </button>
            </footer>
          </article>
        ))}
        {units.length === 0 ? (
          <div className="fleet_empty">
            No UPS is configured. <Link to="/settings">Add one in Settings</Link>.
          </div>
        ) : null}
      </div>

      {units.length > 0 ? <FleetTrends /> : null}

      <section className="chart_card fleet_events" aria-labelledby="fleet-events-title">
        <div className="fleet_section_head">
          <h2 id="fleet-events-title"><i className="fas fa-history" aria-hidden="true" /> Recent events, all UPS units</h2>
          <Link to="/events" className="fleet_link">All events</Link>
        </div>
        {events.length === 0 ? (
          <p className="fleet_muted">No events recorded yet.</p>
        ) : (
          <ul className="fleet_event_list">
            {events.slice(0, 12).map((event) => (
              <li key={event.id} className={event.acknowledged ? 'is-ack' : ''}>
                <span className="fleet_event_type">{event.event_type || 'EVENT'}</span>
                <span className="fleet_event_text">
                  <strong>{event.ups_name || 'UPS'}</strong>
                  {event.event_message ? <span> · {event.event_message}</span> : null}
                </span>
                <time title={fullTime(event.timestamp_utc)}>{agoFromIso(event.timestamp_utc, now)}</time>
              </li>
            ))}
          </ul>
        )}
      </section>
    </section>
  )
}
