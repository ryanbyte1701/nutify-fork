/**
 * "Status details" rows for the UPS Info page (#219, #186).
 *
 * Data driven: a row only appears when the UPS publishes the variable.
 * Accepts both underscore (battery_charger_status) and dotted
 * (battery.charger.status) keys because raw snapshots may keep either form.
 */

export type StatusDetailRow = {
  key: string
  label: string
  value: string
  icon: string
}

function pick(data: Record<string, unknown>, key: string): unknown {
  if (key in data) {
    return data[key]
  }
  const dotted = key.replace(/_/g, '.')
  return dotted in data ? data[dotted] : undefined
}

function present(value: unknown): value is string | number {
  if (value === undefined || value === null) {
    return false
  }
  const text = String(value).trim()
  return text !== '' && text.toUpperCase() !== 'N/A'
}

function capitalize(value: string): string {
  const text = value.trim()
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text
}

export function formatCountdown(value: unknown): string | null {
  const seconds = Number(String(value ?? '').trim())
  if (!Number.isFinite(seconds) || seconds < 0) {
    return null // NUT uses -1 for "no countdown running"
  }
  const whole = Math.round(seconds)
  if (whole < 60) {
    return `${whole} s`
  }
  const hours = Math.floor(whole / 3600)
  const minutes = Math.floor((whole % 3600) / 60)
  const rest = whole % 60
  if (hours > 0) {
    return `${hours} h ${minutes} min`
  }
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`
}

export function formatTestInterval(value: unknown): string | null {
  const seconds = Number(String(value ?? '').trim())
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return null
  }
  const days = seconds / 86400
  return days >= 1 ? `Every ${Math.round(days)} days` : `Every ${Math.round(seconds / 3600)} h`
}

const SENSITIVITY: Record<string, string> = {
  l: 'Low',
  low: 'Low',
  m: 'Medium',
  medium: 'Medium',
  normal: 'Normal',
  h: 'High',
  high: 'High',
}

const BEEPER: Record<string, string> = {
  enabled: 'Enabled',
  disabled: 'Disabled',
  muted: 'Muted',
}

export function buildStatusDetails(data: Record<string, unknown>): StatusDetailRow[] {
  const rows: StatusDetailRow[] = []
  const add = (key: string, label: string, icon: string, format: (value: string) => string | null = capitalize) => {
    const raw = pick(data, key)
    if (!present(raw)) {
      return
    }
    const value = format(String(raw))
    if (value) {
      rows.push({ key, label, value, icon })
    }
  }

  add('battery_charger_status', 'Charger status', 'fa-charging-station')
  add('battery_charger_type', 'Charger type', 'fa-charging-station')
  add('ups_test_result', 'Self-test result', 'fa-clipboard-check', (value) => value.trim())
  add('ups_test_date', 'Last self-test', 'fa-calendar-check', (value) => value.trim())
  add('ups_test_interval', 'Self-test schedule', 'fa-calendar-alt', formatTestInterval)
  add('ups_timer_shutdown', 'Shutdown in', 'fa-power-off', formatCountdown)
  add('ups_timer_start', 'Restart in', 'fa-play', formatCountdown)
  add('ups_timer_reboot', 'Reboot in', 'fa-redo', formatCountdown)
  add('ups_beeper_status', 'Beeper', 'fa-volume-up', (value) => BEEPER[value.trim().toLowerCase()] ?? capitalize(value))
  add('input_sensitivity', 'Input sensitivity', 'fa-sliders-h',
    (value) => SENSITIVITY[value.trim().toLowerCase()] ?? capitalize(value))
  add('input_transfer_reason', 'Last transfer reason', 'fa-exchange-alt')

  // Outlet groups: outlet.N.status with optional outlet.N.desc.
  const outlets = new Map<number, { status?: string; desc?: string }>()
  for (const [rawKey, rawValue] of Object.entries(data)) {
    const match = /^outlet[._](\d+)[._](status|desc)$/.exec(rawKey)
    if (!match || !present(rawValue)) {
      continue
    }
    const index = Number(match[1])
    const entry = outlets.get(index) ?? {}
    entry[match[2] as 'status' | 'desc'] = String(rawValue).trim()
    outlets.set(index, entry)
  }
  const mainOutlet = pick(data, 'outlet_status')
  if (present(mainOutlet)) {
    rows.push({ key: 'outlet_status', label: 'Main outlet', value: capitalize(String(mainOutlet)), icon: 'fa-plug' })
  }
  for (const index of [...outlets.keys()].sort((a, b) => a - b)) {
    const entry = outlets.get(index)
    if (!entry?.status) {
      continue
    }
    rows.push({
      key: `outlet_${index}_status`,
      label: entry.desc ? entry.desc : `Outlet group ${index}`,
      value: capitalize(entry.status),
      icon: 'fa-plug',
    })
  }
  return rows
}
