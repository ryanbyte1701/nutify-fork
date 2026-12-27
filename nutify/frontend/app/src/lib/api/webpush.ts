/**
 * Browser push notifications API (#213).
 */

import { z } from 'zod'

import { requestJson } from './client'

const deviceSchema = z.object({
  id: z.number(),
  label: z.string(),
  username: z.string().default(''),
  fingerprint: z.string(),
  created_at: z.string().nullable().optional(),
  last_success_at: z.string().nullable().optional(),
  last_error: z.string().nullable().optional(),
})

const statusSchema = z.object({
  success: z.boolean(),
  data: z.object({
    public_key: z.string(),
    devices: z.array(deviceSchema),
    target_id: z.number(),
    event_types: z.array(z.string()),
    enabled_events: z.array(z.string()),
    can_edit_events: z.boolean().default(false),
  }),
})

const resultSchema = z.object({ success: z.boolean(), message: z.string().optional() }).passthrough()

export type PushDevice = z.infer<typeof deviceSchema>
export type PushStatus = z.infer<typeof statusSchema>['data']

export async function getPushStatus(targetId?: number | null): Promise<PushStatus> {
  const query = targetId ? `?target_id=${encodeURIComponent(String(targetId))}` : ''
  return (await requestJson(`/api/webpush/status${query}`, statusSchema)).data
}

export async function savePushEvents(targetId: number, events: string[]): Promise<void> {
  await requestJson(`/api/webpush/events?target_id=${encodeURIComponent(String(targetId))}`, resultSchema, {
    method: 'PUT',
    body: JSON.stringify({ events }),
  })
}

export async function registerPushDevice(subscription: PushSubscriptionJSON, label: string): Promise<void> {
  await requestJson('/api/webpush/subscriptions', resultSchema, {
    method: 'POST',
    body: JSON.stringify({ subscription, label }),
  })
}

export async function deletePushDevice(id: number): Promise<void> {
  await requestJson(`/api/webpush/subscriptions/${id}`, resultSchema, { method: 'DELETE' })
}

export async function testPushDevice(id: number): Promise<string> {
  const result = await requestJson(`/api/webpush/subscriptions/${id}/test`, resultSchema, { method: 'POST' })
  return result.message ?? 'Sent'
}
