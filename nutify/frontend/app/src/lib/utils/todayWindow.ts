/**
 * Today's From/To clock times for chart queries.
 *
 * The period menu let users pick From/To times for "Today", but the Power,
 * Battery, Voltage and Energy queries only sent period=today, so the server
 * always returned midnight to now. This adds the chosen times.
 */

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/

export function appendTodayWindow(
  params: URLSearchParams,
  period: { fromTime?: string; toTime?: string; customTime?: boolean },
) {
  // Without a user edit "Today" means midnight to now; the default toTime is
  // the minute the page loaded and would go stale, so it is not sent.
  if (!period.customTime) return
  const from = String(period.fromTime ?? '').slice(0, 5)
  const to = String(period.toTime ?? '').slice(0, 5)
  if (!HHMM.test(from) || !HHMM.test(to)) return
  params.set('from_time', from)
  params.set('to_time', to)
}
