/**
 * Number(null), Number('') and Number(false) are all 0, which turned missing
 * UPS readings into "0.0" values and flat zero lines. This returns NaN for
 * empty input so callers' existing "not a number" paths handle it.
 */
export function toNumericOrNaN(value: unknown): number {
  if (value === null || value === undefined || typeof value === 'boolean') {
    return Number.NaN
  }
  if (typeof value === 'string' && value.trim() === '') {
    return Number.NaN
  }
  return Number(value)
}
