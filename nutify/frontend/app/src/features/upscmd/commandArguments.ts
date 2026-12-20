/**
 * Commands that accept a delay argument in seconds (#218).
 *
 * The defaults mirror NUT's ups.delay.shutdown (20 s) / ups.delay.start
 * (30 s); leaving the field empty lets the driver use its configured delay.
 */

export type DelayArgument = {
  defaultSeconds: number
  hint: string
}

const DELAY_COMMANDS: Record<string, DelayArgument> = {
  'load.off.delay': { defaultSeconds: 20, hint: 'Seconds before the output switches off' },
  'load.on.delay': { defaultSeconds: 30, hint: 'Seconds before the output switches on' },
  'shutdown.return': { defaultSeconds: 20, hint: 'Seconds before the UPS turns off (returns when power is back)' },
  'shutdown.stayoff': { defaultSeconds: 20, hint: 'Seconds before the UPS turns off and stays off' },
  'shutdown.reboot.graceful': { defaultSeconds: 20, hint: 'Seconds before the UPS power-cycles the load' },
}

export const MAX_DELAY_ARGUMENT_SECONDS = 86_400

export function delayArgumentFor(command: string | null): DelayArgument | null {
  if (!command) {
    return null
  }
  return DELAY_COMMANDS[command.trim().toLowerCase()] ?? null
}

/** Returns an error message, or null when the value is empty or a valid delay. */
export function validateDelayArgument(value: string): string | null {
  const text = value.trim()
  if (!text) {
    return null
  }
  if (!/^\d+$/.test(text)) {
    return 'Enter whole seconds'
  }
  if (Number(text) > MAX_DELAY_ARGUMENT_SECONDS) {
    return `At most ${MAX_DELAY_ARGUMENT_SECONDS} seconds`
  }
  return null
}
