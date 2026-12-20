/**
 * Per-event notification delay settings (#205).
 *
 * A delay keeps the notification pending; when the matching recovery event
 * arrives first (ONBATT -> ONLINE, COMMBAD -> COMMOK, OFF -> NOTOFF ...) both
 * notifications are skipped. Events are still recorded immediately.
 */

import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { getNotificationDelays, updateNotificationDelays } from '../../../../lib/api/settings'
import { useAppStore } from '../../../../store/appStore'

export const MAX_NOTIFICATION_DELAY_SECONDS = 3600

export function clampDelay(value: unknown): number {
  const numeric = Math.floor(Number(value))
  if (!Number.isFinite(numeric) || numeric < 0) {
    return 0
  }
  return Math.min(MAX_NOTIFICATION_DELAY_SECONDS, numeric)
}

export function useNotificationDelays() {
  const queryClient = useQueryClient()
  const activeTargetId = useAppStore((state) => state.activeTargetId)
  const queryKey = useMemo(() => ['settings', 'notify', 'delays', activeTargetId], [activeTargetId])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [status, setStatus] = useState<{ tone: 'success' | 'error'; message: string } | null>(null)

  const query = useQuery({
    queryKey,
    queryFn: () => getNotificationDelays(activeTargetId),
  })

  const stored = useMemo<Record<string, number>>(() => {
    const data = query.data?.data
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      return {}
    }
    const result: Record<string, number> = {}
    for (const [eventType, value] of Object.entries(data as Record<string, unknown>)) {
      result[eventType.toUpperCase()] = clampDelay(value)
    }
    return result
  }, [query.data])

  const mutation = useMutation({
    mutationFn: (delays: Record<string, number>) => updateNotificationDelays(delays, activeTargetId),
    onSuccess: async (_payload, delays) => {
      const [eventType, seconds] = Object.entries(delays)[0] ?? ['', 0]
      setStatus({
        tone: 'success',
        message: seconds > 0 ? `${eventType}: notify after ${seconds}s` : `${eventType}: notify immediately`,
      })
      await queryClient.invalidateQueries({ queryKey })
    },
    onError: (error) => {
      setStatus({ tone: 'error', message: error instanceof Error ? error.message : 'Could not save delay' })
    },
  })

  const valueFor = (eventType: string) => drafts[eventType] ?? String(stored[eventType] ?? 0)

  const setDraft = (eventType: string, value: string) => {
    setDrafts((current) => ({ ...current, [eventType]: value }))
  }

  const commit = (eventType: string) => {
    const draft = drafts[eventType]
    if (draft === undefined) {
      return
    }
    const seconds = clampDelay(draft)
    setDrafts((current) => {
      const next = { ...current }
      delete next[eventType]
      return next
    })
    if (seconds === (stored[eventType] ?? 0)) {
      return
    }
    mutation.mutate({ [eventType]: seconds })
  }

  return {
    valueFor,
    setDraft,
    commit,
    status,
    isSaving: mutation.isPending,
    isLoading: query.isLoading,
  }
}
