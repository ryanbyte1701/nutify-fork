/**
 * Custom accent colour.
 *
 * The preset accents are plain CSS (theme-accents.css, skin-material.css).
 * A custom accent is any colour the user picks, so its variables are computed
 * here and set inline on <html>:
 *
 *  - Classic / Next read --ac-500, --ac-400, --ac-300, --ac-alt and --ac-rgb.
 *  - Material 3 derives every tonal role from --md-ref-hue and
 *    --md-ref-chroma (OKLCH), so only those two are needed.
 *
 * Light and dark mode get different lightness steps so text and controls
 * keep their contrast whatever colour is picked.
 */

import type { ColorTheme } from './appearance'

type Oklch = { l: number; c: number; h: number }

const HEX_RE = /^#([0-9a-f]{6})$/i

export function normalizeHex(value: unknown): string | null {
  const text = String(value ?? '').trim()
  const short = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/i.exec(text)
  if (short) {
    return `#${short[1]}${short[1]}${short[2]}${short[2]}${short[3]}${short[3]}`.toLowerCase()
  }
  return HEX_RE.test(text) ? text.toLowerCase() : null
}

function hexToRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

const toLinear = (v: number) => {
  const c = v / 255
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4)
}

const fromLinear = (v: number) => {
  const c = v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055
  return Math.round(Math.min(1, Math.max(0, c)) * 255)
}

export function hexToOklch(hex: string): Oklch {
  const [r, g, b] = hexToRgb(hex).map(toLinear)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s
  const c = Math.sqrt(A * A + B * B)
  let h = (Math.atan2(B, A) * 180) / Math.PI
  if (h < 0) h += 360
  return { l: L, c, h }
}

export function oklchToRgb({ l, c, h }: Oklch): [number, number, number] {
  const rad = (h * Math.PI) / 180
  const A = c * Math.cos(rad)
  const B = c * Math.sin(rad)
  const l_ = (l + 0.3963377774 * A + 0.2158037573 * B) ** 3
  const m_ = (l - 0.1055613458 * A - 0.0638541728 * B) ** 3
  const s_ = (l - 0.0894841775 * A - 1.291485548 * B) ** 3
  const r = 4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
  const g = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
  const b = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.707614701 * s_
  return [fromLinear(r), fromLinear(g), fromLinear(b)]
}

function rgbHex([r, g, b]: [number, number, number]): string {
  return `#${[r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('')}`
}

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value))

/** CSS variables for a custom accent in the given colour mode. */
export function customAccentVariables(hex: string, theme: ColorTheme): Record<string, string> {
  const seed = hexToOklch(hex)
  // Very grey picks keep a hint of colour so focus rings stay visible.
  const chroma = clamp(seed.c, 0.02, 0.2)
  const steps = theme === 'dark' ? [0.74, 0.82, 0.89] : [clamp(seed.l, 0.45, 0.58), 0.66, 0.76]
  const [c500, c400, c300] = steps.map((l) => oklchToRgb({ l, c: chroma, h: seed.h }))
  const alt = oklchToRgb({ l: steps[0], c: chroma, h: (seed.h + 24) % 360 })
  return {
    '--ac-500': rgbHex(c500),
    '--ac-400': rgbHex(c400),
    '--ac-300': rgbHex(c300),
    '--ac-alt': rgbHex(alt),
    '--ac-rgb': c500.join(', '),
    '--md-ref-hue': seed.h.toFixed(1),
    // Material's roles are tuned for chroma ~0.125 at multiplier 1.
    '--md-ref-chroma': clamp(seed.c / 0.125, 0.15, 1.2).toFixed(2),
  }
}

export const CUSTOM_ACCENT_VARIABLES = [
  '--ac-500',
  '--ac-400',
  '--ac-300',
  '--ac-alt',
  '--ac-rgb',
  '--md-ref-hue',
  '--md-ref-chroma',
] as const
