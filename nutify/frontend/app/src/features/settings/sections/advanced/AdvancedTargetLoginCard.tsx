/**
 * AdvancedTargetLoginCard.
 *
 * Optional upsd user name / password for one NUT Manager target. Reading the
 * UPS never needs it; UPS Commands, UPS Variables and stale-data recovery use
 * it when the NUT server only accepts those from a named account.
 */

import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import {
  getTargetCredentials,
  saveTargetCredentials,
  testTargetCredentials,
  type LoginProbeResult,
} from '../../../../lib/api/multiNut'
import type { AlertState } from './advancedNutHelpers'

type Props = {
  targetId: number
  targetName: string
}

export function AdvancedTargetLoginCard({ targetId, targetName }: Props) {
  const queryClient = useQueryClient()
  const queryKey = ['multi-nut', 'credentials', targetId]
  const credentialsQuery = useQuery({ queryKey, queryFn: () => getTargetCredentials(targetId) })
  const stored = credentialsQuery.data

  const [enabled, setEnabled] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState<'save' | 'test' | null>(null)
  const [alert, setAlert] = useState<AlertState>(null)
  const [probe, setProbe] = useState<LoginProbeResult | null>(null)

  useEffect(() => {
    setDirty(false)
    setAlert(null)
    setProbe(null)
    setPassword('')
  }, [targetId])

  useEffect(() => {
    if (stored && !dirty) {
      setEnabled(stored.configured)
      setUsername(stored.username)
      setPassword('')
    }
  }, [stored, dirty])

  const mark = () => {
    setDirty(true)
    setProbe(null)
  }

  const save = async () => {
    setBusy('save')
    setAlert(null)
    try {
      const body = enabled
        ? { username: username.trim(), ...(password ? { password } : {}) }
        : { clear: true }
      const result = await saveTargetCredentials(targetId, body)
      setDirty(false)
      setPassword('')
      setEnabled(result.configured)
      setUsername(result.username)
      setAlert({ tone: 'success', message: result.configured ? 'NUT login saved.' : 'NUT login removed.' })
      await queryClient.invalidateQueries({ queryKey })
    } catch (error) {
      setAlert({ tone: 'danger', message: error instanceof Error ? error.message : 'Could not save the NUT login' })
    } finally {
      setBusy(null)
    }
  }

  const test = async () => {
    setBusy('test')
    setAlert(null)
    setProbe(null)
    try {
      const body = password ? { username: username.trim(), password } : { username: username.trim() }
      setProbe(await testTargetCredentials(targetId, body))
    } catch (error) {
      setAlert({ tone: 'danger', message: error instanceof Error ? error.message : 'Login test failed' })
    } finally {
      setBusy(null)
    }
  }

  const canTest = enabled && username.trim() !== '' && (password !== '' || Boolean(stored?.has_password))
  const passwordPlaceholder = stored?.has_password ? 'Saved (leave empty to keep)' : 'Password from upsd.users'

  return (
    <div className="nut_manager_editor_section nut_login_card" id="multiNutLoginCard">
      <div className="options_notification_card">
        <h3 className="nut_recovery_title"><i className="fas fa-user-lock" /> NUT server login <span className="nut_login_optional">optional</span></h3>
        <div className="card_subtitle" style={{ margin: 0 }}>
          Reading {targetName} never needs a login. Add one if this NUT server only accepts UPS commands, variable
          changes or driver reloads from a named <code>upsd.users</code> account.
        </div>

        {credentialsQuery.isError ? (
          <div className="options_alert options_alert_danger" style={{ marginTop: '10px' }}>
            {credentialsQuery.error instanceof Error ? credentialsQuery.error.message : 'Could not load the NUT login'}
          </div>
        ) : null}

        <div className="nut_manager_editor_checklist" style={{ marginTop: '10px' }}>
          <label className="nut_manager_checkbox_wrap" htmlFor={`login_enabled_${targetId}`}>
            <input
              type="checkbox"
              id={`login_enabled_${targetId}`}
              checked={enabled}
              onChange={(event) => {
                setEnabled(event.target.checked)
                mark()
              }}
            />
            <span>This NUT server needs a user name and password</span>
          </label>
        </div>

        {enabled ? (
          <div className="options_mail_form_grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))' }}>
            <div className="options_mail_form_group">
              <label htmlFor={`login_user_${targetId}`}><i className="fas fa-user" /> User name</label>
              <input
                type="text"
                id={`login_user_${targetId}`}
                className="options_input"
                autoComplete="off"
                spellCheck={false}
                placeholder="monuser"
                maxLength={64}
                value={username}
                onChange={(event) => {
                  setUsername(event.target.value)
                  mark()
                }}
              />
            </div>
            <div className="options_mail_form_group">
              <label htmlFor={`login_password_${targetId}`}><i className="fas fa-key" /> Password</label>
              <div className="nut_login_password">
                <input
                  type={showPassword ? 'text' : 'password'}
                  id={`login_password_${targetId}`}
                  className="options_input"
                  autoComplete="new-password"
                  spellCheck={false}
                  maxLength={128}
                  placeholder={passwordPlaceholder}
                  value={password}
                  onChange={(event) => {
                    setPassword(event.target.value)
                    mark()
                  }}
                />
                <button
                  type="button"
                  className="nut_manager_inline_info_btn"
                  title={showPassword ? 'Hide password' : 'Show password'}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  onClick={() => setShowPassword((value) => !value)}
                >
                  <i className={`fas ${showPassword ? 'fa-eye-slash' : 'fa-eye'}`} />
                </button>
              </div>
            </div>
          </div>
        ) : null}

        {enabled ? (
          <div className="card_subtitle" style={{ margin: '0 0 8px' }}>
            The password is stored encrypted and never shown again. A Synology NAS acting as NUT server uses{' '}
            <code>monuser</code> / <code>secret</code>.
          </div>
        ) : null}

        {probe ? (
          <div className={`options_alert options_alert_${probe.success ? 'success' : 'danger'}`}>{probe.message}</div>
        ) : null}
        {alert ? <div className={`options_alert options_alert_${alert.tone}`}>{alert.message}</div> : null}

        <div className="nut_manager_target_actions">
          <button
            type="button"
            className="options_btn options_btn_primary"
            onClick={() => void save()}
            disabled={busy !== null || !dirty || (enabled && !username.trim())}
          >
            <i className="fas fa-save" /> {busy === 'save' ? 'Saving...' : 'Save login'}
          </button>
          <button type="button" className="options_btn" onClick={() => void test()} disabled={busy !== null || !canTest}>
            <i className="fas fa-vial" /> {busy === 'test' ? 'Testing...' : 'Test login'}
          </button>
        </div>
      </div>
    </div>
  )
}
