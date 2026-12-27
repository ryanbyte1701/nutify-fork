/**
 * AdvancedTargetRecoveryCard.
 *
 * Per-target "stale data" auto-recovery settings and log for the NUT Manager
 * target editor (remote NUT servers such as a Raspberry Pi running upsd).
 */

import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import {
  getTargetRecovery,
  saveTargetRecovery,
  testTargetRecovery,
  type RecoveryAction,
  type RecoveryLogRow,
  type RecoveryPolicy,
  type RecoveryPolicyPayload,
} from '../../../../lib/api/multiNut'
import type { AlertState } from './advancedNutHelpers'
import { confirmAction } from '../../../../i18n/translate'

type Props = {
  targetId: number
  targetName: string
  upsName: string
}

type RecoveryForm = {
  enabled: boolean
  stale_after_seconds: number
  cooldown_seconds: number
  max_attempts_per_hour: number
  action: RecoveryAction
  recovery_username: string
  recovery_password: string
  clear_password: boolean
}

const KIND_LABELS: Record<string, { label: string; icon: string; tone: string }> = {
  stale_detected: { label: 'Stale detected', icon: 'fa-exclamation-triangle', tone: 'warning' },
  recovery_attempt: { label: 'Attempt', icon: 'fa-redo', tone: 'info' },
  recovery_succeeded: { label: 'Succeeded', icon: 'fa-check-circle', tone: 'success' },
  recovery_failed: { label: 'Failed', icon: 'fa-times-circle', tone: 'danger' },
  recovered: { label: 'Recovered', icon: 'fa-heartbeat', tone: 'success' },
  skipped_cooldown: { label: 'Cooldown', icon: 'fa-hourglass-half', tone: 'muted' },
  skipped_limit: { label: 'Hourly limit', icon: 'fa-ban', tone: 'warning' },
}

const ACTION_LABELS: Record<string, string> = {
  reconnect: 'Reconnect',
  driver_reload: 'Reload driver',
}

function formFromPolicy(policy: RecoveryPolicy): RecoveryForm {
  return {
    enabled: policy.enabled,
    stale_after_seconds: policy.stale_after_seconds,
    cooldown_seconds: policy.cooldown_seconds,
    max_attempts_per_hour: policy.max_attempts_per_hour,
    action: policy.action,
    recovery_username: policy.recovery_username,
    recovery_password: '',
    clear_password: false,
  }
}

export function formatRelativeTime(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return '-'
  const then = Date.parse(iso)
  if (!Number.isFinite(then)) return '-'
  const seconds = Math.round((now - then) / 1000)
  const future = seconds < 0
  const abs = Math.abs(seconds)
  let text: string
  if (abs < 10) return future ? 'in a few seconds' : 'just now'
  if (abs < 60) text = `${abs}s`
  else if (abs < 3600) text = `${Math.floor(abs / 60)}m`
  else if (abs < 86400) text = `${Math.floor(abs / 3600)}h ${Math.floor((abs % 3600) / 60)}m`
  else text = `${Math.floor(abs / 86400)}d`
  return future ? `in ${text}` : `${text} ago`
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return ''
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m ${Math.round(seconds % 60)}s`
}

function LogTable({ rows }: { rows: RecoveryLogRow[] }) {
  if (rows.length === 0) {
    return <p className="card_subtitle" style={{ margin: 0 }}>No recovery events yet.</p>
  }
  return (
    <div className="nut_recovery_log_wrap">
      <table className="doc-table nut_recovery_log">
        <thead>
          <tr>
            <th>Time</th>
            <th>Event</th>
            <th>Action</th>
            <th>Detail</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const kind = KIND_LABELS[row.kind] ?? { label: row.kind, icon: 'fa-info-circle', tone: 'muted' }
            const duration = formatDuration(row.duration_seconds)
            return (
              <tr key={row.id}>
                <td data-label="Time" title={new Date(row.timestamp_utc).toLocaleString()}>
                  {formatRelativeTime(row.timestamp_utc)}
                </td>
                <td data-label="Event">
                  <span className={`nut_recovery_kind nut_recovery_kind_${kind.tone}`}>
                    <i className={`fas ${kind.icon}`} /> {kind.label}
                  </span>
                </td>
                <td data-label="Action">{row.action ? ACTION_LABELS[row.action] ?? row.action : '-'}</td>
                <td data-label="Detail" className="nut_recovery_detail">
                  {row.detail || '-'}
                  {duration ? <span className="nut_recovery_duration"> ({duration})</span> : null}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export function AdvancedTargetRecoveryCard({ targetId, targetName, upsName }: Props) {
  const queryClient = useQueryClient()
  const queryKey = ['multi-nut', 'recovery', targetId]
  const recoveryQuery = useQuery({
    queryKey,
    queryFn: () => getTargetRecovery(targetId),
    refetchInterval: 15000,
  })
  const [form, setForm] = useState<RecoveryForm | null>(null)
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [alert, setAlert] = useState<AlertState>(null)
  const [helpOpen, setHelpOpen] = useState(false)

  const data = recoveryQuery.data
  const policy = data?.policy

  useEffect(() => {
    setForm(null)
    setDirty(false)
    setAlert(null)
  }, [targetId])

  useEffect(() => {
    if (policy && !dirty) {
      setForm(formFromPolicy(policy))
    }
  }, [policy, dirty])

  const update = (patch: Partial<RecoveryForm>) => {
    setForm((prev) => (prev ? { ...prev, ...patch } : prev))
    setDirty(true)
  }

  const save = async () => {
    if (!form) return
    setSaving(true)
    setAlert(null)
    const body: RecoveryPolicyPayload = {
      enabled: form.enabled,
      stale_after_seconds: form.stale_after_seconds,
      cooldown_seconds: form.cooldown_seconds,
      max_attempts_per_hour: form.max_attempts_per_hour,
      action: form.action,
      recovery_username: form.recovery_username.trim(),
    }
    if (form.clear_password) body.recovery_password = ''
    else if (form.recovery_password) body.recovery_password = form.recovery_password
    try {
      const result = await saveTargetRecovery(targetId, body)
      setDirty(false)
      setForm(formFromPolicy(result.policy))
      setAlert({
        tone: result.warnings.length ? 'info' : 'success',
        message: result.warnings.length ? `Saved. ${result.warnings.join(' ')}` : 'Recovery settings saved.',
      })
      await queryClient.invalidateQueries({ queryKey })
    } catch (error) {
      setAlert({ tone: 'danger', message: error instanceof Error ? error.message : 'Could not save recovery settings' })
    } finally {
      setSaving(false)
    }
  }

  const runTest = async () => {
    if (!policy) return
    if (dirty) {
      setAlert({ tone: 'info', message: 'Save your changes first; Test now uses the stored settings.' })
      return
    }
    if (
      policy.action === 'driver_reload' &&
      !confirmAction(`Ask the NUT server to reload the "${upsName}" driver now? Readings pause for a few seconds.`)
    ) {
      return
    }
    setTesting(true)
    setAlert(null)
    try {
      const result = await testTargetRecovery(targetId)
      setAlert({
        tone: result.success ? 'success' : 'danger',
        message: `${result.success ? 'Recovery test succeeded' : 'Recovery test failed'} (${formatDuration(result.duration_seconds)}): ${result.detail}`,
      })
    } catch (error) {
      setAlert({ tone: 'danger', message: error instanceof Error ? error.message : 'Recovery test failed' })
    } finally {
      setTesting(false)
      await queryClient.invalidateQueries({ queryKey })
    }
  }

  const state = data?.state
  const passwordPlaceholder = policy?.has_password ? 'Saved (leave empty to keep)' : 'Password of the upsd account'

  return (
    <div className="nut_manager_editor_section nut_recovery_card" id="multiNutRecoveryCard">
      <div className="options_notification_card">
        <div className="nut_recovery_header">
          <div>
            <h3 className="nut_recovery_title"><i className="fas fa-first-aid" /> Stale data recovery</h3>
            <div className="card_subtitle" style={{ margin: 0 }}>
              When <code>upsc</code> keeps reporting <em>Data stale</em> or <em>Driver not connected</em> for {targetName},
              Nutify can try to fix it and log what happened.
            </div>
          </div>
          <button type="button" className="nut_manager_inline_info_btn" title="How stale data recovery works" onClick={() => setHelpOpen((open) => !open)}>
            <i className="fas fa-info-circle" />
          </button>
        </div>

        {helpOpen ? (
          <div className="options_alert options_alert_info nut_recovery_help">
            <p style={{ marginTop: 0 }}>
              <strong>Reconnect</strong> only re-reads the UPS from Nutify. <strong>Reload driver</strong> asks the NUT
              server to restart its driver with <code>upscmd ... driver.reload-or-exit</code> (NUT 2.8+, falls back to{' '}
              <code>driver.reload</code>). On Debian / Raspberry Pi OS systemd restarts the <code>nut-driver@</code> unit.
            </p>
            <p>For the reload action add an account with instant-command rights to <code>upsd.users</code> on the NUT server, then reload upsd:</p>
            <pre className="nut_recovery_pre">{`[nutify]
  password = <strong password>
  instcmds = driver.reload-or-exit driver.reload`}</pre>
            <p style={{ marginBottom: 0 }}>
              Without an account here Nutify tries the credentials from <code>upsmon.conf</code> MONITOR lines. A watchdog
              on the NUT server itself (e.g. cron running <code>systemctl restart nut-driver@{upsName}</code> when upsc
              says stale) remains a good backup.
            </p>
          </div>
        ) : null}

        {recoveryQuery.isError ? (
          <div className="options_alert options_alert_danger">
            {recoveryQuery.error instanceof Error ? recoveryQuery.error.message : 'Could not load recovery settings'}
          </div>
        ) : null}

        {state ? (
          <div className="nut_manager_target_meta nut_recovery_state">
            <span>
              <strong>Data:</strong>{' '}
              {state.stale ? (
                <span className="nut_recovery_kind nut_recovery_kind_warning">
                  stale for {formatDuration(state.stale_seconds)}
                </span>
              ) : (
                <span className="nut_recovery_kind nut_recovery_kind_success">fresh</span>
              )}
            </span>
            {state.recovery_running ? <span><strong>Recovery:</strong> running…</span> : null}
            <span><strong>Last attempt:</strong> {formatRelativeTime(state.last_attempt_at)}</span>
            <span><strong>Attempts (1h):</strong> {state.attempts_last_hour}{policy ? ` / ${policy.max_attempts_per_hour}` : ''}</span>
            {state.next_attempt_allowed_at ? (
              <span><strong>Next allowed:</strong> {formatRelativeTime(state.next_attempt_allowed_at)}</span>
            ) : null}
          </div>
        ) : null}

        {form ? (
          <>
            <div className="nut_manager_editor_checklist" style={{ marginTop: '10px' }}>
              <label className="nut_manager_checkbox_wrap" htmlFor={`recovery_enabled_${targetId}`}>
                <input
                  type="checkbox"
                  id={`recovery_enabled_${targetId}`}
                  checked={form.enabled}
                  onChange={(event) => update({ enabled: event.target.checked })}
                />
                <span>Automatically recover when data goes stale</span>
              </label>
            </div>
            <div className="options_mail_form_grid nut_recovery_grid">
              <div className="options_mail_form_group">
                <label htmlFor={`recovery_action_${targetId}`}><i className="fas fa-tools" /> Action</label>
                <select
                  id={`recovery_action_${targetId}`}
                  className="options_input"
                  value={form.action}
                  onChange={(event) => update({ action: event.target.value as RecoveryAction })}
                >
                  <option value="reconnect">Reconnect only</option>
                  <option value="driver_reload">Reload driver on the NUT server</option>
                </select>
              </div>
              <div className="options_mail_form_group">
                <label htmlFor={`recovery_stale_after_${targetId}`}><i className="fas fa-stopwatch" /> Stale after (s)</label>
                <input
                  type="number"
                  id={`recovery_stale_after_${targetId}`}
                  className="options_input"
                  min={15}
                  max={86400}
                  value={form.stale_after_seconds}
                  onChange={(event) => update({ stale_after_seconds: Number(event.target.value) })}
                />
              </div>
              <div className="options_mail_form_group">
                <label htmlFor={`recovery_cooldown_${targetId}`}><i className="fas fa-hourglass-half" /> Cooldown (s)</label>
                <input
                  type="number"
                  id={`recovery_cooldown_${targetId}`}
                  className="options_input"
                  min={30}
                  max={86400}
                  value={form.cooldown_seconds}
                  onChange={(event) => update({ cooldown_seconds: Number(event.target.value) })}
                />
              </div>
              <div className="options_mail_form_group">
                <label htmlFor={`recovery_max_${targetId}`}><i className="fas fa-tachometer-alt" /> Max attempts / hour</label>
                <input
                  type="number"
                  id={`recovery_max_${targetId}`}
                  className="options_input"
                  min={1}
                  max={60}
                  value={form.max_attempts_per_hour}
                  onChange={(event) => update({ max_attempts_per_hour: Number(event.target.value) })}
                />
              </div>
              {form.action === 'driver_reload' ? (
                <>
                  <div className="options_mail_form_group">
                    <label htmlFor={`recovery_user_${targetId}`}><i className="fas fa-user-shield" /> upsd user</label>
                    <input
                      type="text"
                      id={`recovery_user_${targetId}`}
                      className="options_input"
                      autoComplete="off"
                      placeholder="nutify"
                      value={form.recovery_username}
                      onChange={(event) => update({ recovery_username: event.target.value })}
                    />
                  </div>
                  <div className="options_mail_form_group">
                    <label htmlFor={`recovery_password_${targetId}`}><i className="fas fa-key" /> upsd password</label>
                    <input
                      type="password"
                      id={`recovery_password_${targetId}`}
                      className="options_input"
                      autoComplete="new-password"
                      placeholder={passwordPlaceholder}
                      value={form.recovery_password}
                      disabled={form.clear_password}
                      onChange={(event) => update({ recovery_password: event.target.value })}
                    />
                    {policy?.has_password ? (
                      <label className="nut_manager_checkbox_wrap nut_recovery_clear" htmlFor={`recovery_clear_${targetId}`}>
                        <input
                          type="checkbox"
                          id={`recovery_clear_${targetId}`}
                          checked={form.clear_password}
                          onChange={(event) =>
                            update({
                              clear_password: event.target.checked,
                              recovery_password: '',
                              recovery_username: event.target.checked ? '' : form.recovery_username,
                            })
                          }
                        />
                        <span>Remove saved account</span>
                      </label>
                    ) : null}
                  </div>
                </>
              ) : null}
            </div>
            {form.action === 'driver_reload' ? (
              <div className="card_subtitle" style={{ margin: '0 0 8px' }}>
                Needs an <code>upsd.users</code> account with <code>instcmds = driver.reload-or-exit</code> (or ALL) on the NUT
                server. The password is stored encrypted and never shown again.
              </div>
            ) : null}
            <div className="nut_manager_target_actions">
              <button type="button" className="options_btn options_btn_primary" onClick={() => void save()} disabled={saving || testing || !dirty}>
                <i className="fas fa-save" /> {saving ? 'Saving...' : 'Save recovery settings'}
              </button>
              <button type="button" className="options_btn" onClick={() => void runTest()} disabled={saving || testing || !policy}>
                <i className="fas fa-vial" /> {testing ? 'Running...' : 'Test now'}
              </button>
              <button type="button" className="options_btn options_btn_secondary" onClick={() => void recoveryQuery.refetch()} disabled={recoveryQuery.isFetching}>
                <i className="fas fa-sync-alt" /> Refresh
              </button>
            </div>
          </>
        ) : recoveryQuery.isLoading ? (
          <p className="card_subtitle">Loading recovery settings…</p>
        ) : null}

        {alert ? <div className={`options_alert options_alert_${alert.tone}`} style={{ marginTop: '10px' }}>{alert.message}</div> : null}

        <div className="nut_recovery_log_section">
          <div className="card_subtitle" style={{ margin: '12px 0 6px' }}><strong>Recovery log</strong> (latest {data?.log.length ?? 0})</div>
          <LogTable rows={data?.log ?? []} />
        </div>
      </div>
    </div>
  )
}
