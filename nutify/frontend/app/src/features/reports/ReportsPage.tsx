/**
 * Reports page: preview or email a report for any period, and schedule
 * recurring reports.
 *
 * Review fixes (1.0 functionality review):
 * - The preview showed the report's raw HTML source in a <pre>; it now renders
 *   in a sandboxed frame (no scripts) and can be opened in a new tab.
 * - Schedule errors such as "Select a mail configuration" were shown in the
 *   other card, so Create Schedule looked like it did nothing. Each card now
 *   has its own message right under its buttons.
 * - Report modules were an unlabeled multi-select of internal names and week
 *   days a "0-6 comma list"; they are now checkboxes and day toggles.
 * - Saved schedules list their time in local time (the API stores UTC) with
 *   day names and readable report names.
 * - "Today" used the UTC date, so evenings in the Americas picked tomorrow.
 * - Dates were sent as UTC midnight, so west of UTC every report started a day
 *   early (15-21 Dec came out as 14-21 Dec).
 */

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'

import { PageHeader } from '../../components/PageHeader'
import {
  createReportSchedule,
  deleteReportSchedule,
  generateReport,
  listReportSchedules,
  sendReport,
  testReportSchedule,
  type SaveScheduleInput,
} from '../../lib/api/reports'
import { getMailConfigs } from '../../lib/api/settings'
import { useAppStore } from '../../store/appStore'
import { resolveRollingPeriod } from '../../lib/utils/reportPeriods'
import './reports.css'
import { confirmAction } from '../../i18n/translate'

type ScheduleRow = {
  id: number
  time: string
  days: number[]
  reports: string[]
  period_type: string
  enabled: boolean
  mail_config_id: number | null
}

type Message = { tone: 'success' | 'danger' | 'info'; text: string } | null

const REPORT_MODULES: ReadonlyArray<{ id: string; label: string }> = [
  { id: 'energy', label: 'Energy and cost' },
  { id: 'power', label: 'Power' },
  { id: 'battery', label: 'Battery' },
  { id: 'voltage', label: 'Voltage' },
  { id: 'events', label: 'Events' },
  { id: 'ups_info', label: 'UPS information' },
]

const PRESETS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'last_week', label: 'Last 7 days' },
  { value: 'last_month', label: 'Last 30 days' },
  { value: 'last_year', label: 'Last 12 months' },
]

const SCHEDULE_PERIOD_OPTIONS = [
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'last_week', label: 'Last 7 days' },
  { value: 'last_month', label: 'Last 30 days' },
  { value: 'last_year', label: 'Last 12 months' },
  { value: 'weekly', label: 'Previous calendar week' },
  { value: 'monthly', label: 'Previous calendar month' },
]

/** Cron weekday numbers (0 = Sunday), shown Monday first. */
const WEEKDAYS: ReadonlyArray<{ value: number; short: string; long: string }> = [
  { value: 1, short: 'Mon', long: 'Monday' },
  { value: 2, short: 'Tue', long: 'Tuesday' },
  { value: 3, short: 'Wed', long: 'Wednesday' },
  { value: 4, short: 'Thu', long: 'Thursday' },
  { value: 5, short: 'Fri', long: 'Friday' },
  { value: 6, short: 'Sat', long: 'Saturday' },
  { value: 0, short: 'Sun', long: 'Sunday' },
]

function dateInputValue(value: Date) {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function rangeForPreset(preset: string): { from: string; to: string } | null {
  const now = new Date()
  if (preset === 'yesterday') {
    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
    return { from: dateInputValue(yesterday), to: dateInputValue(yesterday) }
  }
  if (preset === 'last_week' || preset === 'last_month' || preset === 'last_year') {
    return resolveRollingPeriod(preset, now)
  }
  return null
}

function asScheduleRows(payload: unknown): ScheduleRow[] {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    return []
  }
  const body = payload as Record<string, unknown>
  const data = Array.isArray(body.data) ? body.data : []
  return data.map((item) => {
    const row = item as Record<string, unknown>
    const rawDays = Array.isArray(row.days) ? row.days : String(row.days ?? '').split(',')
    const rawReports = Array.isArray(row.reports) ? row.reports : String(row.reports ?? '').split(',')
    return {
      id: Number(row.id ?? 0),
      time: String(row.time_local ?? row.time ?? ''),
      days: rawDays.map((day) => Number(day)).filter((day) => Number.isInteger(day) && day >= 0 && day <= 6),
      reports: rawReports.map((report) => String(report).trim()).filter(Boolean),
      period_type: String(row.period_type ?? 'yesterday'),
      enabled: Boolean(row.enabled),
      mail_config_id: Number.isFinite(Number(row.mail_config_id)) ? Number(row.mail_config_id) : null,
    }
  })
}

function describeDays(days: number[]): string {
  if (days.length === 0 || days.length === 7) return 'Every day'
  const sorted = WEEKDAYS.filter((day) => days.includes(day.value))
  if (sorted.length === 5 && sorted.every((day) => day.value >= 1 && day.value <= 5)) return 'Weekdays'
  if (sorted.length === 2 && days.includes(0) && days.includes(6)) return 'Weekends'
  return sorted.map((day) => day.short).join(', ')
}

function moduleLabel(id: string): string {
  return REPORT_MODULES.find((module) => module.id === id)?.label ?? id
}

function periodLabel(value: string): string {
  return SCHEDULE_PERIOD_OPTIONS.find((option) => option.value === value)?.label ?? value
}

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

function Notice({ message }: { message: Message }) {
  if (!message) return null
  return (
    <div className={`options_alert options_alert_${message.tone}`} role={message.tone === 'danger' ? 'alert' : 'status'}>
      {message.text}
    </div>
  )
}

export function ReportsPage() {
  const activeTargetId = useAppStore((state) => state.activeTargetId)

  const initialRange = rangeForPreset('yesterday') ?? { from: dateInputValue(new Date()), to: dateInputValue(new Date()) }
  const [preset, setPreset] = useState('yesterday')
  const [fromDate, setFromDate] = useState(initialRange.from)
  const [toDate, setToDate] = useState(initialRange.to)
  const [recipientList, setRecipientList] = useState('')
  const [reportHtml, setReportHtml] = useState<string>('')
  const [reportMessage, setReportMessage] = useState<Message>(null)
  const [scheduleMessage, setScheduleMessage] = useState<Message>(null)
  const [pendingAction, setPendingAction] = useState<string | null>(null)

  const [scheduleReports, setScheduleReports] = useState<string[]>(['energy', 'power', 'battery'])
  const [scheduleTime, setScheduleTime] = useState('08:00')
  const [scheduleDays, setScheduleDays] = useState<number[]>([1, 2, 3, 4, 5])
  const [schedulePeriodType, setSchedulePeriodType] = useState('yesterday')
  const [scheduleMailConfigId, setScheduleMailConfigId] = useState<number | null>(null)
  const [scheduleEnabled, setScheduleEnabled] = useState(true)

  const { data: schedulePayload, refetch: refetchSchedules } = useQuery({
    queryKey: ['reports', 'schedules', activeTargetId],
    queryFn: () => listReportSchedules(activeTargetId),
    refetchInterval: 30_000,
  })

  const { data: mailPayload, isLoading: mailLoading } = useQuery({
    queryKey: ['reports', 'mail-configs', activeTargetId],
    queryFn: () => getMailConfigs(activeTargetId),
    refetchInterval: 60_000,
  })

  const schedules = useMemo(() => asScheduleRows(schedulePayload), [schedulePayload])
  const mailConfigs = useMemo(() => {
    const body = mailPayload as Record<string, unknown> | undefined
    const data = body && Array.isArray(body.data) ? body.data : []
    return data.map((item) => {
      const row = item as Record<string, unknown>
      const toEmail = String(row.to_email ?? '').trim()
      const fromEmail = String(row.from_email ?? '').trim()
      const username = String(row.username ?? '').trim()
      const smtpServer = String(row.smtp_server ?? '').trim()
      return {
        id: Number(row.id ?? 0),
        label: toEmail || fromEmail || username || smtpServer || `Mail setup ${String(row.id ?? '')}`,
      }
    })
  }, [mailPayload])
  const effectiveMailConfigId = scheduleMailConfigId ?? (mailConfigs.length === 1 ? mailConfigs[0].id : null)

  const schedulePayloadBase = (): SaveScheduleInput => ({
    reports: scheduleReports,
    period_type: schedulePeriodType,
    days: [...scheduleDays].sort((a, b) => a - b),
    time: scheduleTime,
    mail_config_id: effectiveMailConfigId ?? 0,
    enabled: scheduleEnabled,
  })

  const choosePreset = (value: string) => {
    const range = rangeForPreset(value)
    if (!range) return
    setPreset(value)
    setFromDate(range.from)
    setToDate(range.to)
  }

  // Local dates, no "Z": with a UTC suffix the server read 15 Dec 00:00 UTC
  // as 14 Dec in the Americas and the report started a day early.
  const reportRequest = () => ({
    from_date: `${fromDate}T00:00:00`,
    to_date: `${toDate}T23:59:59`,
    report_type: preset,
  })

  const validRange = Boolean(fromDate && toDate && fromDate <= toDate)

  const handleGenerateReport = async () => {
    if (!validRange) {
      setReportMessage({ tone: 'danger', text: 'The start date must be on or before the end date.' })
      return
    }
    setPendingAction('generate')
    setReportMessage(null)
    try {
      const payload = await generateReport(reportRequest(), activeTargetId)
      const html = String(payload.html ?? '')
      setReportHtml(html)
      setReportMessage(html ? null : { tone: 'info', text: 'The report came back empty for this period.' })
    } catch (error: unknown) {
      setReportMessage({ tone: 'danger', text: errorText(error, 'Could not generate the report') })
    } finally {
      setPendingAction(null)
    }
  }

  const handleSendReport = async () => {
    if (!validRange) {
      setReportMessage({ tone: 'danger', text: 'The start date must be on or before the end date.' })
      return
    }
    const recipients = recipientList
      .split(/[,;\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
    const invalid = recipients.filter((item) => !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(item))
    if (invalid.length) {
      setReportMessage({ tone: 'danger', text: `Not a valid email address: ${invalid.join(', ')}` })
      return
    }
    setPendingAction('send')
    setReportMessage(null)
    try {
      await sendReport({ ...reportRequest(), recipients }, activeTargetId)
      setReportMessage({
        tone: 'success',
        text: recipients.length ? `Report sent to ${recipients.join(', ')}.` : 'Report sent to the default mail recipient.',
      })
    } catch (error: unknown) {
      setReportMessage({ tone: 'danger', text: errorText(error, 'Could not send the report') })
    } finally {
      setPendingAction(null)
    }
  }

  const scheduleProblem = (): string | null => {
    if (mailConfigs.length === 0) return 'Set up email first (Settings > Notification Channels > Mail).'
    if (!effectiveMailConfigId) return 'Choose which mail setup sends the report.'
    if (scheduleReports.length === 0) return 'Pick at least one section for the report.'
    if (scheduleDays.length === 0) return 'Pick at least one day.'
    if (!/^\d{2}:\d{2}$/.test(scheduleTime)) return 'Enter a time.'
    return null
  }

  const handleCreateSchedule = async () => {
    const problem = scheduleProblem()
    if (problem) {
      setScheduleMessage({ tone: 'danger', text: problem })
      return
    }
    setPendingAction('create-schedule')
    setScheduleMessage(null)
    try {
      await createReportSchedule(schedulePayloadBase(), activeTargetId)
      setScheduleMessage({
        tone: 'success',
        text: `Scheduled: ${describeDays(scheduleDays).toLowerCase()} at ${scheduleTime}.`,
      })
      await refetchSchedules()
    } catch (error: unknown) {
      setScheduleMessage({ tone: 'danger', text: errorText(error, 'Could not create the schedule') })
    } finally {
      setPendingAction(null)
    }
  }

  const handleTestSchedule = async () => {
    const problem = scheduleProblem()
    if (problem) {
      setScheduleMessage({ tone: 'danger', text: problem })
      return
    }
    setPendingAction('test-schedule')
    setScheduleMessage(null)
    try {
      await testReportSchedule(schedulePayloadBase(), activeTargetId)
      setScheduleMessage({ tone: 'success', text: 'Test report sent. Check the inbox of the chosen mail setup.' })
    } catch (error: unknown) {
      setScheduleMessage({ tone: 'danger', text: errorText(error, 'Could not send the test report') })
    } finally {
      setPendingAction(null)
    }
  }

  const handleDeleteSchedule = async (scheduleId: number) => {
    if (!confirmAction('Delete this report schedule?')) return
    setPendingAction(`delete-${scheduleId}`)
    setScheduleMessage(null)
    try {
      await deleteReportSchedule(scheduleId, activeTargetId)
      setScheduleMessage({ tone: 'success', text: 'Schedule deleted.' })
      await refetchSchedules()
    } catch (error: unknown) {
      setScheduleMessage({ tone: 'danger', text: errorText(error, 'Could not delete the schedule') })
    } finally {
      setPendingAction(null)
    }
  }

  const openPreviewTab = () => {
    const url = URL.createObjectURL(new Blob([reportHtml], { type: 'text/html' }))
    window.open(url, '_blank', 'noopener')
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
  }

  const toggleIn = <T,>(list: T[], value: T): T[] =>
    list.includes(value) ? list.filter((item) => item !== value) : [...list, value]

  return (
    <section className="page reports_page">
      <PageHeader title="Reports" subtitle="Preview or email a report for any period, or send one on a schedule." />

      <article className="chart_card reports_card">
        <h2 className="reports_title"><i className="fas fa-file-alt" aria-hidden="true" /> Create a report</h2>

        <div className="reports_presets" role="group" aria-label="Period">
          {PRESETS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={`reports_chip${preset === option.value ? ' is-active' : ''}`}
              aria-pressed={preset === option.value}
              onClick={() => choosePreset(option.value)}
            >
              {option.label}
            </button>
          ))}
          <button
            type="button"
            className={`reports_chip${preset === 'custom' ? ' is-active' : ''}`}
            aria-pressed={preset === 'custom'}
            onClick={() => setPreset('custom')}
          >
            Custom dates
          </button>
        </div>

        <div className="reports_grid">
          <label className="reports_field">
            <span>From</span>
            <input
              className="options_input"
              type="date"
              value={fromDate}
              max={toDate || undefined}
              onChange={(event) => {
                setFromDate(event.target.value)
                setPreset('custom')
              }}
            />
          </label>
          <label className="reports_field">
            <span>To</span>
            <input
              className="options_input"
              type="date"
              value={toDate}
              min={fromDate || undefined}
              onChange={(event) => {
                setToDate(event.target.value)
                setPreset('custom')
              }}
            />
          </label>
          <label className="reports_field reports_field_wide">
            <span>Email to <small>(optional; leave empty for the default mail recipient)</small></span>
            <input
              className="options_input"
              type="text"
              inputMode="email"
              autoComplete="off"
              value={recipientList}
              onChange={(event) => setRecipientList(event.target.value)}
              placeholder="you@example.com, team@example.com"
            />
          </label>
        </div>

        <div className="reports_actions">
          <button className="options_btn options_btn_primary" type="button" disabled={pendingAction !== null} onClick={() => void handleGenerateReport()}>
            <i className={`fas ${pendingAction === 'generate' ? 'fa-circle-notch fa-spin' : 'fa-eye'}`} aria-hidden="true" />
            {pendingAction === 'generate' ? 'Building preview…' : 'Preview'}
          </button>
          <button className="options_btn" type="button" disabled={pendingAction !== null} onClick={() => void handleSendReport()}>
            <i className={`fas ${pendingAction === 'send' ? 'fa-circle-notch fa-spin' : 'fa-paper-plane'}`} aria-hidden="true" />
            {pendingAction === 'send' ? 'Sending…' : 'Email report'}
          </button>
        </div>
        <Notice message={reportMessage} />

        {reportHtml ? (
          <div className="reports_preview">
            <div className="reports_preview_bar">
              <span>Preview · {fromDate === toDate ? fromDate : `${fromDate} to ${toDate}`}</span>
              <span className="reports_preview_actions">
                <button type="button" className="options_btn" onClick={openPreviewTab}>
                  <i className="fas fa-external-link-alt" aria-hidden="true" /> Open in new tab
                </button>
                <button type="button" className="options_btn" onClick={() => setReportHtml('')}>
                  <i className="fas fa-times" aria-hidden="true" /> Close
                </button>
              </span>
            </div>
            {/* sandbox="" : no scripts, no forms, no navigation of this page. */}
            <iframe className="reports_preview_frame" title="Report preview" sandbox="" srcDoc={reportHtml} />
          </div>
        ) : null}
      </article>

      <article className="chart_card reports_card">
        <h2 className="reports_title"><i className="fas fa-calendar-alt" aria-hidden="true" /> Send a report on a schedule</h2>

        {!mailLoading && mailConfigs.length === 0 ? (
          <div className="options_alert options_alert_info">
            Scheduled reports are sent by email. <Link to="/settings?tab=provider">Set up email</Link> first.
          </div>
        ) : null}

        <fieldset className="reports_fieldset">
          <legend>Include</legend>
          <div className="reports_checks">
            {REPORT_MODULES.map((module) => (
              <label key={module.id} className="reports_check">
                <input
                  type="checkbox"
                  checked={scheduleReports.includes(module.id)}
                  onChange={() => setScheduleReports((list) => toggleIn(list, module.id))}
                />
                <span>{module.label}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset className="reports_fieldset">
          <legend>Days</legend>
          <div className="reports_days" role="group" aria-label="Days">
            {WEEKDAYS.map((day) => (
              <button
                key={day.value}
                type="button"
                className={`reports_day${scheduleDays.includes(day.value) ? ' is-active' : ''}`}
                aria-pressed={scheduleDays.includes(day.value)}
                aria-label={day.long}
                onClick={() => setScheduleDays((list) => toggleIn(list, day.value))}
              >
                {day.short}
              </button>
            ))}
          </div>
          <div className="reports_day_shortcuts">
            <button type="button" className="reports_link" onClick={() => setScheduleDays([1, 2, 3, 4, 5])}>Weekdays</button>
            <button type="button" className="reports_link" onClick={() => setScheduleDays([0, 1, 2, 3, 4, 5, 6])}>Every day</button>
            <button type="button" className="reports_link" onClick={() => setScheduleDays([1])}>Mondays</button>
          </div>
        </fieldset>

        <div className="reports_grid">
          <label className="reports_field">
            <span>Time</span>
            <input className="options_input" type="time" value={scheduleTime} onChange={(event) => setScheduleTime(event.target.value)} />
          </label>
          <label className="reports_field">
            <span>Covering</span>
            <select className="options_input" value={schedulePeriodType} onChange={(event) => setSchedulePeriodType(event.target.value)}>
              {SCHEDULE_PERIOD_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </label>
          <label className="reports_field">
            <span>Send with</span>
            <select
              className="options_input"
              value={effectiveMailConfigId ?? ''}
              disabled={mailConfigs.length === 0}
              onChange={(event) => setScheduleMailConfigId(Number(event.target.value) || null)}
            >
              {mailConfigs.length === 0 ? <option value="">No email set up</option> : null}
              {mailConfigs.length > 1 ? <option value="">Choose a mail setup…</option> : null}
              {mailConfigs.map((config) => (
                <option key={config.id} value={config.id}>{config.label}</option>
              ))}
            </select>
          </label>
          <label className="reports_check reports_check_inline">
            <input type="checkbox" checked={scheduleEnabled} onChange={(event) => setScheduleEnabled(event.target.checked)} />
            <span>Active</span>
          </label>
        </div>

        <div className="reports_actions">
          <button className="options_btn options_btn_primary" type="button" disabled={pendingAction !== null} onClick={() => void handleCreateSchedule()}>
            <i className={`fas ${pendingAction === 'create-schedule' ? 'fa-circle-notch fa-spin' : 'fa-plus'}`} aria-hidden="true" />
            {pendingAction === 'create-schedule' ? 'Saving…' : 'Create schedule'}
          </button>
          <button className="options_btn" type="button" disabled={pendingAction !== null} onClick={() => void handleTestSchedule()}>
            <i className={`fas ${pendingAction === 'test-schedule' ? 'fa-circle-notch fa-spin' : 'fa-vial'}`} aria-hidden="true" />
            {pendingAction === 'test-schedule' ? 'Sending test…' : 'Send a test now'}
          </button>
        </div>
        <Notice message={scheduleMessage} />

        <h3 className="reports_subtitle">Scheduled reports</h3>
        {schedules.length === 0 ? (
          <p className="reports_muted">No scheduled reports yet.</p>
        ) : (
          <ul className="reports_schedule_list">
            {schedules.map((schedule) => (
              <li key={schedule.id} className={`reports_schedule${schedule.enabled ? '' : ' is-paused'}`}>
                <div className="reports_schedule_when">
                  <strong>{schedule.time}</strong>
                  <span>{describeDays(schedule.days)}</span>
                </div>
                <div className="reports_schedule_what">
                  <span>{schedule.reports.map(moduleLabel).join(', ') || 'No sections'}</span>
                  <small>
                    {periodLabel(schedule.period_type)}
                    {schedule.enabled ? '' : ' · paused'}
                  </small>
                </div>
                <button
                  className="options_btn reports_delete"
                  type="button"
                  aria-label={`Delete schedule at ${schedule.time}`}
                  title="Delete schedule"
                  disabled={pendingAction === `delete-${schedule.id}`}
                  onClick={() => void handleDeleteSchedule(schedule.id)}
                >
                  <i className="fas fa-trash" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </article>
    </section>
  )
}
