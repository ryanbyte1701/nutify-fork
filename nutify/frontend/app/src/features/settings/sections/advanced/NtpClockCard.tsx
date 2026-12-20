/**
 * NTP clock-drift card (Settings → Advanced → Clock).
 */

import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  describeOffset,
  getTimeSyncStatus,
  runTimeSyncCheck,
  saveTimeSyncConfig,
  type TimeSyncStatus,
} from '../../../../lib/api/timesync'

const STATUS_LABEL: Record<TimeSyncStatus['status'], string> = {
  ok: 'In sync',
  drift: 'Clock drift',
  error: 'NTP unreachable',
  disabled: 'Disabled',
  unknown: 'Not checked yet',
}

const STATUS_COLOR: Record<TimeSyncStatus['status'], string> = {
  ok: '#22c55e',
  drift: '#f59e0b',
  error: '#ef4444',
  disabled: '#94a3b8',
  unknown: '#94a3b8',
}

export function NtpClockCard({ isAdmin }: { isAdmin: boolean }) {
  const queryClient = useQueryClient()
  const statusQuery = useQuery({
    queryKey: ['system', 'time'],
    queryFn: getTimeSyncStatus,
    refetchInterval: 60_000,
  })
  const status = statusQuery.data

  const [serversText, setServersText] = useState('')
  const [intervalMinutes, setIntervalMinutes] = useState('60')
  const [enabled, setEnabled] = useState(true)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    if (!status) {
      return
    }
    setServersText(status.config.servers.join(', '))
    setIntervalMinutes(String(Math.round(status.config.interval_seconds / 60)))
    setEnabled(status.config.enabled)
  }, [status])

  const onResult = (data: TimeSyncStatus) => {
    queryClient.setQueryData(['system', 'time'], data)
    setMessage(null)
  }

  const checkMutation = useMutation({ mutationFn: runTimeSyncCheck, onSuccess: onResult })
  const saveMutation = useMutation({
    mutationFn: () =>
      saveTimeSyncConfig({
        enabled,
        servers: serversText.split(',').map((item) => item.trim()).filter(Boolean),
        interval_seconds: Math.max(1, Number(intervalMinutes) || 60) * 60,
      }),
    onSuccess: (data) => {
      onResult(data)
      setMessage('Saved.')
    },
    onError: (error: unknown) => setMessage(error instanceof Error ? error.message : 'Could not save NTP settings'),
  })

  const state = status?.status ?? 'unknown'
  const lastCheck = status?.last_check ? new Date(status.last_check).toLocaleString() : 'never'

  return (
    <div className="options_notification_card" style={{ marginTop: '1rem', marginBottom: 0 }}>
      <div className="options_nutify_header">
        <div className="options_nutify_icon">
          <i className="fas fa-satellite-dish" />
        </div>
        <div className="options_nutify_title_container">
          <span className="options_nutify_title">Time sync (NTP)</span>
          <span className="options_nutify_description">
            Compares this server&apos;s clock with NTP servers and warns when it drifts. Nutify does not change the
            host clock; fix drift in your NAS/host time settings (on Synology: Control Panel → Regional Options → Time).
          </span>
        </div>
      </div>

      <div className="ntp-status-grid">
        <div>
          <span className="ntp-label">Status</span>
          <span className="ntp-value">
            <span className="ntp-dot" style={{ background: STATUS_COLOR[state] }} aria-hidden="true" />
            {STATUS_LABEL[state]}
          </span>
        </div>
        <div>
          <span className="ntp-label">Offset</span>
          <span className="ntp-value">{describeOffset(status?.offset_ms)}</span>
        </div>
        <div>
          <span className="ntp-label">Server</span>
          <span className="ntp-value">
            {status?.server ? `${status.server}${status.stratum ? ` (stratum ${status.stratum})` : ''}` : '—'}
          </span>
        </div>
        <div>
          <span className="ntp-label">Last check</span>
          <span className="ntp-value">{lastCheck}</span>
        </div>
      </div>

      {status?.error ? <p className="ntp-error">{status.error}</p> : null}

      {isAdmin ? (
        <div className="ntp-form">
          <label className="ntp-field">
            <span>NTP servers (comma-separated)</span>
            <input
              type="text"
              className="options_input"
              value={serversText}
              onChange={(event) => setServersText(event.target.value)}
              placeholder="pool.ntp.org, time.cloudflare.com"
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <label className="ntp-field ntp-field--short">
            <span>Check every (minutes)</span>
            <input
              type="number"
              min={1}
              max={1440}
              className="options_input"
              value={intervalMinutes}
              onChange={(event) => setIntervalMinutes(event.target.value)}
            />
          </label>
          <label className="ntp-field ntp-field--toggle">
            <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
            <span>Enabled</span>
          </label>
          <div className="ntp-actions">
            <button
              type="button"
              className="options_btn options_btn_secondary"
              onClick={() => checkMutation.mutate()}
              disabled={checkMutation.isPending}
            >
              <i className="fas fa-rotate" /> {checkMutation.isPending ? 'Checking…' : 'Check now'}
            </button>
            <button
              type="button"
              className="options_btn options_btn_primary"
              onClick={() => saveMutation.mutate()}
              disabled={saveMutation.isPending}
            >
              <i className="fas fa-save" /> Save
            </button>
          </div>
          {message ? <p className="ntp-message">{message}</p> : null}
        </div>
      ) : null}
    </div>
  )
}
