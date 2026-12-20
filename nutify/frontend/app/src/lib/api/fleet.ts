/**
 * Fleet overview API: every UPS with server-computed warnings and alarms.
 */

import { z } from 'zod'

import { requestJson } from './client'

const num = z.number().nullable().optional()

export const fleetAlertSchema = z.object({
  severity: z.enum(['alarm', 'warning', 'info']),
  code: z.string(),
  message: z.string(),
  detail: z.string().optional().default(''),
  target_id: z.number().optional(),
  target_name: z.string().nullable().optional(),
})

export const fleetUnitSchema = z.object({
  id: z.number(),
  name: z.string().nullable().optional(),
  ups_name: z.string().nullable().optional(),
  host: z.string().nullable().optional(),
  port: z.number().nullable().optional(),
  is_primary: z.boolean().optional(),
  location: z.string().nullable().optional(),
  status: z.string().nullable().optional(),
  state: z.enum(['ok', 'warning', 'alarm', 'offline']),
  offline: z.boolean(),
  offline_reason: z.string().nullable().optional(),
  last_update: z.string().nullable().optional(),
  age_seconds: num,
  model: z.string().nullable().optional(),
  manufacturer: z.string().nullable().optional(),
  battery_charge: num,
  battery_runtime: num,
  ups_load: num,
  ups_realpower: num,
  realpower_nominal: num,
  input_voltage: num,
  output_voltage: num,
  battery_temperature: num,
  stale: z.boolean().optional(),
  recovery_enabled: z.boolean().optional(),
  recovery_running: z.boolean().optional(),
  alerts: z.array(fleetAlertSchema),
})

export const fleetEventSchema = z.object({
  id: z.number(),
  timestamp_utc: z.string().nullable().optional(),
  ups_name: z.string().nullable().optional(),
  event_type: z.string().nullable().optional(),
  event_message: z.string().nullable().optional(),
  acknowledged: z.boolean().optional(),
  target_id: z.number().nullable().optional(),
})

export const fleetOverviewSchema = z.object({
  generated_at: z.string(),
  monitoring_profile: z.string().optional(),
  totals: z.object({
    units: z.number(),
    ok: z.number(),
    warning: z.number(),
    alarm: z.number(),
    offline: z.number(),
    on_battery: z.number(),
    alarms: z.number(),
    warnings: z.number(),
    total_power_w: num,
    total_capacity_w: num,
    lowest_runtime_s: num,
  }),
  alerts: z.array(fleetAlertSchema),
  units: z.array(fleetUnitSchema),
  events: z.array(fleetEventSchema),
})

export type FleetOverview = z.infer<typeof fleetOverviewSchema>
export type FleetUnit = z.infer<typeof fleetUnitSchema>
export type FleetAlert = z.infer<typeof fleetAlertSchema>

export async function getFleetOverview(): Promise<FleetOverview> {
  const payload = await requestJson(
    '/api/fleet/overview',
    z.object({ success: z.boolean(), data: fleetOverviewSchema }),
  )
  return payload.data
}
