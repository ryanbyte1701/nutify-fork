/**
 * Defaults for the setup wizard, taken from docker-compose (TZ, NUTIFY_CURRENCY)
 * via the bootstrap payload.
 */

import { useAppStore } from '../../../store/appStore'

export function setupDefaults(): { timezone: string; currency: string } {
  const defaults = useAppStore.getState().bootstrap?.defaults
  const timezone = String(defaults?.timezone ?? '').trim() || 'UTC'
  const currency = String(defaults?.currency ?? '').trim().toUpperCase()
  return { timezone, currency: /^[A-Z]{3}$/.test(currency) ? currency : 'EUR' }
}
