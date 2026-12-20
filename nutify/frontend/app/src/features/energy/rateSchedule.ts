/**
 * Time-of-use schedule helpers (client-side mirror of core/energy/rates.py).
 *
 * Used for the live timeline preview and form validation; the server stays
 * the source of truth for cost calculations.
 */

import type { RateRule } from './energyRatesApi'

export const DAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const MONTH_LABELS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const MAX_RULES = 24

export type LocalDateParts = {
  year: number
  month: number
  day: number
  weekday: number
  minute: number
}

export type TimelineSegment = {
  startMinute: number
  endMinute: number
  name: string
  price: number
  ruleIndex: number | null
}

export function parseHHMM(value: string, allow24 = false): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(value ?? '').trim())
  if (!match) {
    return null
  }
  const hours = Number(match[1])
  const minutes = Number(match[2])
  if (minutes > 59) {
    return null
  }
  if (allow24 && hours === 24 && minutes === 0) {
    return 1440
  }
  if (hours > 23) {
    return null
  }
  return hours * 60 + minutes
}

export function formatMinute(minute: number): string {
  const safe = Math.max(0, Math.min(1440, Math.round(minute)))
  return `${String(Math.floor(safe / 60)).padStart(2, '0')}:${String(safe % 60).padStart(2, '0')}`
}

function dayAllowed(rule: RateRule, weekday: number, month: number): boolean {
  if (!rule.days_of_week.includes(weekday)) {
    return false
  }
  return rule.months.length === 0 || rule.months.includes(month)
}

function previousDay(parts: LocalDateParts): { weekday: number; month: number } {
  const date = new Date(Date.UTC(parts.year, parts.month - 1, parts.day))
  date.setUTCDate(date.getUTCDate() - 1)
  return { weekday: (date.getUTCDay() + 6) % 7, month: date.getUTCMonth() + 1 }
}

export function ruleMatchesAt(rule: RateRule, parts: LocalDateParts, minute: number): boolean {
  const start = parseHHMM(rule.start_time) ?? 0
  const end = parseHHMM(rule.end_time, true) ?? start
  if (start === end || (start === 0 && end === 1440)) {
    return dayAllowed(rule, parts.weekday, parts.month)
  }
  if (start < end) {
    return minute >= start && minute < end && dayAllowed(rule, parts.weekday, parts.month)
  }
  if (minute >= start) {
    return dayAllowed(rule, parts.weekday, parts.month)
  }
  if (minute < end) {
    const prev = previousDay(parts)
    return dayAllowed(rule, prev.weekday, prev.month)
  }
  return false
}

export function resolveRuleAt(rules: RateRule[], parts: LocalDateParts, minute: number): number | null {
  let best: number | null = null
  rules.forEach((rule, index) => {
    if (!ruleMatchesAt(rule, parts, minute)) {
      return
    }
    if (best === null || rule.priority > rules[best].priority) {
      best = index
    }
  })
  return best
}

/** Wall-clock timeline for one local day (DST transitions are ignored in the preview). */
export function buildDayTimeline(rules: RateRule[], parts: LocalDateParts, flatPrice: number): TimelineSegment[] {
  const marks = new Set<number>([0, 1440])
  for (const rule of rules) {
    const start = parseHHMM(rule.start_time)
    const end = parseHHMM(rule.end_time, true)
    if (start !== null) marks.add(start)
    if (end !== null) marks.add(end)
  }
  const sorted = [...marks].sort((left, right) => left - right)
  const segments: TimelineSegment[] = []
  for (let i = 0; i < sorted.length - 1; i += 1) {
    const startMinute = sorted[i]
    const endMinute = sorted[i + 1]
    if (endMinute <= startMinute) continue
    const ruleIndex = resolveRuleAt(rules, parts, startMinute)
    const name = ruleIndex === null ? 'Standard' : rules[ruleIndex].name || `Rate ${ruleIndex + 1}`
    const price = ruleIndex === null ? flatPrice : rules[ruleIndex].price_per_kwh
    const last = segments[segments.length - 1]
    if (last && last.ruleIndex === ruleIndex && last.price === price) {
      last.endMinute = endMinute
    } else {
      segments.push({ startMinute, endMinute, name, price, ruleIndex })
    }
  }
  return segments
}

export function localDateParts(timezone: string, now: Date = new Date()): LocalDateParts {
  let formatter: Intl.DateTimeFormat
  try {
    formatter = new Intl.DateTimeFormat('en-US', {
      timeZone: timezone || 'UTC',
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      hourCycle: 'h23',
      weekday: 'short',
    })
  } catch {
    formatter = new Intl.DateTimeFormat('en-US', {
      year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', hourCycle: 'h23', weekday: 'short',
    })
  }
  const values: Record<string, string> = {}
  for (const part of formatter.formatToParts(now)) {
    values[part.type] = part.value
  }
  const weekday = DAY_LABELS.indexOf(values.weekday ?? 'Mon')
  return {
    year: Number(values.year),
    month: Number(values.month),
    day: Number(values.day),
    weekday: weekday < 0 ? 0 : weekday,
    minute: (Number(values.hour) % 24) * 60 + Number(values.minute),
  }
}

export type RuleDraft = {
  id: string
  name: string
  price: string
  days: number[]
  startTime: string
  endTime: string
  months: number[]
  priority: string
}

export function draftFromRule(rule: RateRule, index: number): RuleDraft {
  return {
    id: `rule-${index}-${Math.random().toString(36).slice(2, 8)}`,
    name: rule.name,
    price: String(rule.price_per_kwh),
    days: [...rule.days_of_week],
    startTime: rule.start_time,
    endTime: rule.end_time,
    months: [...rule.months],
    priority: String(rule.priority ?? 0),
  }
}

export function newDraft(index: number, flatPrice: number): RuleDraft {
  return {
    id: `rule-new-${Date.now()}-${index}`,
    name: index === 0 ? 'Off-peak' : `Rate ${index + 1}`,
    price: String(flatPrice || 0),
    days: [0, 1, 2, 3, 4, 5, 6],
    startTime: '22:00',
    endTime: '06:00',
    months: [],
    priority: '0',
  }
}

/** Validate drafts the same way the server does; returns rules or per-row errors. */
export function draftsToRules(drafts: RuleDraft[]): { rules: RateRule[]; errors: Record<string, string> } {
  const errors: Record<string, string> = {}
  const rules: RateRule[] = []
  drafts.forEach((draft, index) => {
    const problems: string[] = []
    const name = draft.name.trim() || `Rate ${index + 1}`
    if (name.length > 40) problems.push('name too long (max 40)')
    const priceText = draft.price.trim().replace(',', '.')
    const price = Number(priceText)
    if (!priceText || !Number.isFinite(price) || price < 0) {
      problems.push('price must be a number ≥ 0')
    } else if (Math.abs(price * 1e6 - Math.round(price * 1e6)) > 1e-6 * Math.max(1, price * 1e6)) {
      problems.push('price allows at most 6 decimals')
    }
    if (parseHHMM(draft.startTime) === null) problems.push('start time must be HH:MM')
    if (parseHHMM(draft.endTime, true) === null) problems.push('end time must be HH:MM')
    if (draft.days.length === 0) problems.push('select at least one day')
    const priority = Number(draft.priority.trim() || '0')
    if (!Number.isInteger(priority) || priority < -1000 || priority > 1000) problems.push('priority must be an integer (-1000…1000)')
    if (problems.length) {
      errors[draft.id] = problems.join(', ')
      return
    }
    rules.push({
      name,
      price_per_kwh: Math.round(price * 1e6) / 1e6,
      days_of_week: [...draft.days].sort((a, b) => a - b),
      start_time: formatMinute(parseHHMM(draft.startTime) ?? 0),
      end_time: draft.endTime.trim() === '24:00' ? '24:00' : formatMinute(parseHHMM(draft.endTime) ?? 0),
      months: draft.months.length === 12 ? [] : [...draft.months].sort((a, b) => a - b),
      priority,
    })
  })
  return { rules, errors }
}
