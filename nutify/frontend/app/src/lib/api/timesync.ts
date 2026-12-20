/**
 * NTP clock-drift status and configuration.
 */

import { z } from 'zod'

import { requestJson } from './client'

const timeStatusSchema = z.object({
  status: z.enum(['unknown', 'ok', 'drift', 'error', 'disabled']).catch('unknown'),
  offset_ms: z.number().nullable().optional(),
  delay_ms: z.number().nullable().optional(),
  stratum: z.number().nullable().optional(),
  server: z.string().nullable().optional(),
  error: z.string().nullable().optional(),
  last_check: z.string().nullable().optional(),
  system_time_utc: z.string().optional(),
  config: z.object({
    enabled: z.boolean(),
    servers: z.array(z.string()),
    interval_seconds: z.number(),
    max_drift_ms: z.number(),
    source: z.string().optional(),
  }),
})

const envelope = z.object({ success: z.boolean(), data: timeStatusSchema })

export type TimeSyncStatus = z.infer<typeof timeStatusSchema>

export async function getTimeSyncStatus(): Promise<TimeSyncStatus> {
  return (await requestJson('/api/system/time', envelope)).data
}

export async function runTimeSyncCheck(): Promise<TimeSyncStatus> {
  return (await requestJson('/api/system/time/check', envelope, { method: 'POST', body: '{}' })).data
}

export async function saveTimeSyncConfig(input: {
  enabled?: boolean
  servers?: string[]
  interval_seconds?: number
}): Promise<TimeSyncStatus> {
  return (
    await requestJson('/api/system/time/ntp', envelope, {
      method: 'PUT',
      body: JSON.stringify(input),
    })
  ).data
}

export function describeOffset(offsetMs: number | null | undefined): string {
  if (offsetMs === null || offsetMs === undefined || !Number.isFinite(offsetMs)) {
    return 'unknown'
  }
  const abs = Math.abs(offsetMs)
  const direction = offsetMs > 0 ? 'behind' : 'ahead of'
  if (abs < 1000) {
    return `${abs.toFixed(0)} ms ${direction} NTP`
  }
  return `${(abs / 1000).toFixed(abs < 10_000 ? 2 : 1)} s ${direction} NTP`
}
