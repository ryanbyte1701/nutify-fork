/**
 * Energy rates and comparisons API.
 *
 * Time-of-use rate schedule (#202) and period comparison (#183) endpoints.
 */

import { ApiError, withTarget } from '../../lib/api/client'

export type RateRule = {
  name: string
  price_per_kwh: number
  days_of_week: number[]
  start_time: string
  end_time: string
  months: number[]
  priority: number
}

export type ActiveRate = {
  name: string
  price_per_kwh: number
  source: 'rule' | 'flat'
  rule_index: number | null
  until_utc: string | null
}

export type EnergyRatesPayload = {
  success: boolean
  target_id: number | null
  rules: RateRule[]
  flat_price: number
  currency: string
  currency_symbol: string
  timezone: string
  current_rate: ActiveRate
  max_rules: number
}

export type ComparisonValue = {
  start_utc: string
  end_utc: string
  energy_kwh: number | null
  cost: number | null
  samples: number
}

export type ComparisonPeriod = {
  label: string
  previous_label: string
  current: ComparisonValue
  previous: ComparisonValue
  previous_to_date: ComparisonValue
  change_pct: { energy: number | null; cost: number | null }
}

export type ComparisonBucket = ComparisonValue & { key: string; label: string }

export type EnergyComparisonsPayload = {
  success: boolean
  error?: string
  currency?: string
  currency_symbol?: string
  timezone?: string
  time_of_use?: boolean
  periods: Partial<Record<'day' | 'week' | 'month' | 'year', ComparisonPeriod>>
  monthly: ComparisonBucket[]
  daily: ComparisonBucket[]
}

async function requestEnergyJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  })
  const text = await response.text()
  let body: Record<string, unknown> = {}
  try {
    body = text ? (JSON.parse(text) as Record<string, unknown>) : {}
  } catch {
    body = {}
  }
  if (!response.ok) {
    const errors = Array.isArray(body.errors) ? (body.errors as unknown[]).map(String) : []
    const message = errors.length ? errors.join('\n') : String(body.error ?? `HTTP ${response.status}`)
    throw new ApiError(message, response.status)
  }
  return body as T
}

export function getEnergyRates(targetId: number | null): Promise<EnergyRatesPayload> {
  return requestEnergyJson<EnergyRatesPayload>(withTarget('/api/energy/rates', targetId))
}

export function saveEnergyRates(rules: RateRule[], targetId: number | null): Promise<EnergyRatesPayload> {
  return requestEnergyJson<EnergyRatesPayload>(withTarget('/api/energy/rates', targetId), {
    method: 'PUT',
    body: JSON.stringify({ rules }),
  })
}

export function getEnergyComparisons(targetId: number | null): Promise<EnergyComparisonsPayload> {
  return requestEnergyJson<EnergyComparisonsPayload>(withTarget('/api/energy/comparisons', targetId))
}
