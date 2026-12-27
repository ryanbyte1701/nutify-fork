/**
 * App & Language settings: interface language (#209) and browser push
 * notifications on this device (#213).
 */

import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { getLanguagePreference, LANGUAGE_OPTIONS, setLanguagePreference } from '../../../i18n/languages'
import { confirmAction } from '../../../i18n/translate'
import { deletePushDevice, getPushStatus, savePushEvents, testPushDevice } from '../../../lib/api/webpush'
import {
  currentFingerprint,
  disablePush,
  enablePush,
  getPushSupport,
  isInstalled,
  type PushSupport,
} from '../../../lib/webapp/pushSubscription'
import { useAppStore } from '../../../store/appStore'
import { LEGACY_NOTIFICATION_EVENTS } from './shared/notificationEvents'

type Notice = { kind: 'success' | 'error' | 'info'; text: string } | null

const SUPPORT_TEXT: Record<Exclude<PushSupport, 'supported'>, string> = {
  insecure: 'Browser notifications need Nutify to be opened over HTTPS (or on localhost).',
  'needs-install': 'On iPhone and iPad, add Nutify to the Home Screen first (Share > Add to Home Screen), then open it from there.',
  unsupported: 'This browser does not support push notifications.',
}

function formatWhen(value?: string | null): string {
  if (!value) return 'never'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

export function AppSection() {
  const queryClient = useQueryClient()
  const activeTargetId = useAppStore((state) => state.activeTargetId)
  const support = useMemo(() => getPushSupport(), [])
  const [fingerprint, setFingerprint] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<Notice>(null)
  const [eventsDraft, setEventsDraft] = useState<string[] | null>(null)

  const statusQuery = useQuery({
    queryKey: ['webpush', 'status', activeTargetId ?? null],
    queryFn: () => getPushStatus(activeTargetId),
  })
  const status = statusQuery.data

  useEffect(() => {
    if (support === 'supported') {
      currentFingerprint().then(setFingerprint).catch(() => setFingerprint(null))
    }
  }, [support, status?.devices.length])

  useEffect(() => {
    setEventsDraft(null)
  }, [activeTargetId])

  const thisDevice = status?.devices.find((device) => device.fingerprint === fingerprint) ?? null
  const selectedEvents = eventsDraft ?? status?.enabled_events ?? []
  const eventLabels = useMemo(() => {
    const labels = new Map(LEGACY_NOTIFICATION_EVENTS.map((event) => [event.eventType, event.title]))
    return (status?.event_types ?? []).map((code) => ({ code, label: labels.get(code) ?? code }))
  }, [status?.event_types])

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['webpush'] })

  const run = async (action: () => Promise<string | void>, success: string) => {
    setBusy(true)
    setNotice(null)
    try {
      const message = await action()
      setNotice({ kind: 'success', text: typeof message === 'string' && message ? message : success })
      await refresh()
      setFingerprint(await currentFingerprint().catch(() => null))
    } catch (error) {
      setNotice({ kind: 'error', text: error instanceof Error ? error.message : String(error) })
    } finally {
      setBusy(false)
    }
  }

  const toggleEvent = (code: string) => {
    const next = selectedEvents.includes(code)
      ? selectedEvents.filter((item) => item !== code)
      : [...selectedEvents, code]
    setEventsDraft(next)
  }

  return (
    <div className="settings_app_section">
      <div className="options_card">
        <div className="card_header">
          <h2>Language</h2>
          <p className="card_subtitle">Applies to this browser. Texts without a translation stay in English.</p>
        </div>
        <label className="options_form_label" htmlFor="appLanguage">Interface language</label>
        <select
          id="appLanguage"
          className="options_input"
          value={getLanguagePreference()}
          onChange={(event) => setLanguagePreference(event.target.value)}
        >
          {LANGUAGE_OPTIONS.map((language) => (
            <option key={language.value} value={language.value} translate="no">{language.name}</option>
          ))}
        </select>
      </div>

      <div className="options_card mt-4">
        <div className="card_header">
          <h2>Notifications on this device</h2>
          <p className="card_subtitle">
            Encrypted browser notifications, also when Nutify is closed. Works in desktop browsers, on Android,
            and on iPhone/iPad when Nutify is added to the Home Screen.
          </p>
        </div>

        {support !== 'supported' ? (
          <p className="settings_app_note">{SUPPORT_TEXT[support]}</p>
        ) : (
          <div className="settings_app_actions">
            <span className="settings_app_state">
              {thisDevice ? `This browser is registered as "${thisDevice.label}".` : 'This browser is not registered.'}
              {isInstalled() ? ' (installed app)' : ''}
            </span>
            {thisDevice ? (
              <>
                <button type="button" className="execute-button" disabled={busy}
                  onClick={() => run(() => testPushDevice(thisDevice.id), 'Test notification sent.')}>
                  <i className="fas fa-paper-plane" aria-hidden="true" /> Send test
                </button>
                <button type="button" className="execute-button secondary" disabled={busy}
                  onClick={() => run(async () => { await disablePush(); await deletePushDevice(thisDevice.id) }, 'Notifications turned off for this browser.')}>
                  Turn off here
                </button>
              </>
            ) : (
              <button type="button" className="execute-button" disabled={busy || !status}
                onClick={() => run(() => enablePush(status!.public_key), 'Notifications turned on for this browser.')}>
                <i className="fas fa-bell" aria-hidden="true" /> Turn on for this browser
              </button>
            )}
          </div>
        )}

        {notice ? <div className={`alert alert-${notice.kind === 'error' ? 'danger' : notice.kind} mt-3`} role="status">{notice.text}</div> : null}

        <h3 className="settings_app_subhead">Events that send a notification for this UPS</h3>
        {status && !status.can_edit_events ? (
          <p className="settings_app_note">Only an administrator can change these.</p>
        ) : null}
        <div className="settings_app_events">
          {eventLabels.map(({ code, label }) => (
            <label key={code} className="settings_app_event">
              <input
                type="checkbox"
                checked={selectedEvents.includes(code)}
                disabled={!status?.can_edit_events || busy}
                onChange={() => toggleEvent(code)}
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
        {status?.can_edit_events ? (
          <button type="button" className="execute-button mt-3" disabled={busy || eventsDraft === null}
            onClick={() => run(async () => { await savePushEvents(status.target_id, selectedEvents); setEventsDraft(null) }, 'Notification events saved.')}>
            Save events
          </button>
        ) : null}
        <p className="settings_app_note">
          Sent when this UPS uses all notification channels (the default). Short power dips follow the delay set
          for the event.
        </p>

        <h3 className="settings_app_subhead">Registered devices</h3>
        {status && status.devices.length === 0 ? <p className="settings_app_note">No devices yet.</p> : null}
        <ul className="settings_app_devices">
          {(status?.devices ?? []).map((device) => (
            <li key={device.id}>
              <div>
                <strong translate="no">{device.label}</strong>
                {device.username ? <span className="settings_app_muted" translate="no"> · {device.username}</span> : null}
                {device.fingerprint === fingerprint ? <span className="settings_app_badge">this browser</span> : null}
                <div className="settings_app_muted">
                  Last delivered: {formatWhen(device.last_success_at)}
                  {device.last_error ? ` · last error: ${device.last_error}` : ''}
                </div>
              </div>
              <div className="settings_app_device_actions">
                <button type="button" className="execute-button secondary" disabled={busy}
                  onClick={() => run(() => testPushDevice(device.id), 'Test notification sent.')}>Test</button>
                <button type="button" className="execute-button secondary" disabled={busy}
                  onClick={() => {
                    if (confirmAction(`Remove "${device.label}"? It stops receiving notifications.`)) {
                      void run(() => deletePushDevice(device.id), 'Device removed.')
                    }
                  }}>Remove</button>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
