/**
 * User-defined battery information (#184): types, API calls and helpers.
 */

import { withTarget } from '../../lib/api/client'

export type BatteryInfoField = {
  value: string | null
  source: 'user' | 'nut' | null
  nut_value: string | null
}

export type BatteryAge = {
  years: number
  months: number
  total_months: number
  text: string
  since: string
  source: 'user' | 'nut' | null
}

export type BatteryInfo = {
  override: Partial<Record<'battery_type' | 'install_date' | 'mfr_date', string>>
  fields: Record<'battery_type' | 'install_date' | 'mfr_date', BatteryInfoField>
  age: BatteryAge | null
}

export type BatteryOverrideInput = {
  battery_type: string
  install_date: string
  mfr_date: string
}

export const COMMON_BATTERY_TYPES = ['PbAc', 'VRLA AGM', 'Gel', 'Li-ion', 'LiFePO4', 'NiMH', 'NiCd']

const EMPTY_FIELD: BatteryInfoField = { value: null, source: null, nut_value: null }

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function parseField(value: unknown): BatteryInfoField {
  const record = asRecord(value)
  const source = record.source === 'user' || record.source === 'nut' ? record.source : null
  return {
    value: typeof record.value === 'string' && record.value ? record.value : null,
    source,
    nut_value: typeof record.nut_value === 'string' && record.nut_value ? record.nut_value : null,
  }
}

export function parseBatteryInfo(payload: unknown): BatteryInfo {
  const data = asRecord(asRecord(payload).data)
  const fields = asRecord(data.fields)
  const override = asRecord(data.override)
  const ageRecord = asRecord(data.age)
  const age = typeof ageRecord.text === 'string'
    ? {
      years: Number(ageRecord.years ?? 0),
      months: Number(ageRecord.months ?? 0),
      total_months: Number(ageRecord.total_months ?? 0),
      text: String(ageRecord.text),
      since: String(ageRecord.since ?? ''),
      source: ageRecord.source === 'user' || ageRecord.source === 'nut' ? ageRecord.source : null,
    } as BatteryAge
    : null
  const pick = (key: string) => (typeof override[key] === 'string' && override[key] ? String(override[key]) : undefined)
  return {
    override: {
      battery_type: pick('battery_type'),
      install_date: pick('install_date'),
      mfr_date: pick('mfr_date'),
    },
    fields: {
      battery_type: fields.battery_type ? parseField(fields.battery_type) : EMPTY_FIELD,
      install_date: fields.install_date ? parseField(fields.install_date) : EMPTY_FIELD,
      mfr_date: fields.mfr_date ? parseField(fields.mfr_date) : EMPTY_FIELD,
    },
    age,
  }
}

export async function fetchBatteryInfo(targetId: number | null): Promise<BatteryInfo> {
  const response = await fetch(withTarget('/api/battery/overrides', targetId), { credentials: 'same-origin' })
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }
  return parseBatteryInfo(await response.json())
}

export class BatteryOverrideError extends Error {
  public readonly fields: Record<string, string>

  constructor(message: string, fields: Record<string, string>) {
    super(message)
    this.fields = fields
  }
}

export async function saveBatteryOverrides(input: BatteryOverrideInput, targetId: number | null): Promise<BatteryInfo> {
  const response = await fetch(withTarget('/api/settings/battery-overrides', targetId), {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
  const payload = asRecord(await response.json().catch(() => ({})))
  if (!response.ok || payload.success === false) {
    const fields: Record<string, string> = {}
    for (const [key, value] of Object.entries(asRecord(payload.fields))) {
      fields[key] = String(value)
    }
    throw new BatteryOverrideError(String(payload.error ?? `HTTP ${response.status}`), fields)
  }
  return parseBatteryInfo(payload)
}
