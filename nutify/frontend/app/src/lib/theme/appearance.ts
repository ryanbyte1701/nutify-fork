import { CUSTOM_ACCENT_VARIABLES, customAccentVariables, normalizeHex } from './customAccent'

export type InterfaceSkin = 'material' | 'classic' | 'next'
/** Resolved color mode applied to the document. */
export type ColorTheme = 'light' | 'dark'
/** What the user picked: a fixed mode or follow the operating system. */
export type ColorPreference = ColorTheme | 'system'
export type AccentColor =
  | 'default'
  | 'blue'
  | 'indigo'
  | 'violet'
  | 'pink'
  | 'rose'
  | 'red'
  | 'orange'
  | 'amber'
  | 'lime'
  | 'emerald'
  | 'cyan'
  | 'slate'
  | 'custom'

export type AppearancePreference = {
  skin: InterfaceSkin
  color: ColorPreference
  accent: AccentColor
  /** Hex colour used when accent is 'custom'. */
  customAccent: string
}

export const DEFAULT_CUSTOM_ACCENT = '#ff6b35'

/** Preset accents, in colour-wheel order. 'custom' is offered separately. */
export const ACCENT_OPTIONS: ReadonlyArray<{ id: Exclude<AccentColor, 'custom'>; label: string; swatch: string }> = [
  { id: 'default', label: 'Teal', swatch: '#2fb9a9' },
  { id: 'cyan', label: 'Cyan', swatch: '#06b6d4' },
  { id: 'blue', label: 'Blue', swatch: '#3b82f6' },
  { id: 'indigo', label: 'Indigo', swatch: '#6366f1' },
  { id: 'violet', label: 'Violet', swatch: '#8b5cf6' },
  { id: 'pink', label: 'Pink', swatch: '#ec4899' },
  { id: 'rose', label: 'Rose', swatch: '#f43f5e' },
  { id: 'red', label: 'Red', swatch: '#dc2626' },
  { id: 'orange', label: 'Orange', swatch: '#f97316' },
  { id: 'amber', label: 'Amber', swatch: '#f59e0b' },
  { id: 'lime', label: 'Lime', swatch: '#65a30d' },
  { id: 'emerald', label: 'Emerald', swatch: '#10b981' },
  { id: 'slate', label: 'Slate', swatch: '#64748b' },
]

export const APPEARANCE_SKIN_STORAGE_KEY = 'nutify.appearance.skin'
export const APPEARANCE_COLOR_STORAGE_KEY = 'theme'
export const APPEARANCE_ACCENT_STORAGE_KEY = 'nutify.appearance.accent'
export const APPEARANCE_CUSTOM_ACCENT_STORAGE_KEY = 'nutify.appearance.accentCustom'
export const APPEARANCE_EVENT = 'nutify:appearance-changed'

const ACCENT_IDS = new Set<string>([...ACCENT_OPTIONS.map((option) => option.id), 'custom'])

/** Skin used when nothing (or something unrecognised) is stored. */
export const DEFAULT_SKIN: InterfaceSkin = 'material'

const SKIN_IDS = new Set<string>(['material', 'classic', 'next'])

/**
 * Saved choices are always respected ('classic' and 'next' keep working
 * exactly as before). Only a missing or unknown value falls back to the
 * default skin, which is Material 3.
 */
function normalizeSkin(value: unknown): InterfaceSkin {
  const normalized = String(value ?? '').trim().toLowerCase()
  if (normalized === 'material3' || normalized === 'm3') {
    return 'material'
  }
  return (SKIN_IDS.has(normalized) ? normalized : DEFAULT_SKIN) as InterfaceSkin
}

function normalizeColor(value: unknown): ColorPreference {
  const normalized = String(value ?? '').trim().toLowerCase()
  if (normalized === 'light' || normalized === 'system') {
    return normalized
  }
  return 'dark'
}

function normalizeAccent(value: unknown): AccentColor {
  const normalized = String(value ?? '').trim().toLowerCase()
  return (ACCENT_IDS.has(normalized) ? normalized : 'default') as AccentColor
}

function systemPrefersLight(): boolean {
  try {
    return window.matchMedia('(prefers-color-scheme: light)').matches
  } catch {
    return false
  }
}

export function resolveColorTheme(color: ColorPreference): ColorTheme {
  if (color === 'system') {
    return systemPrefersLight() ? 'light' : 'dark'
  }
  return color
}

export function getAppearancePreference(): AppearancePreference {
  if (typeof window === 'undefined') {
    return { skin: DEFAULT_SKIN, color: 'dark', accent: 'default', customAccent: DEFAULT_CUSTOM_ACCENT }
  }

  let storedSkin: string | null = null
  let storedColor: string | null = null
  let storedAccent: string | null = null
  let storedCustom: string | null = null
  try {
    storedSkin = window.localStorage.getItem(APPEARANCE_SKIN_STORAGE_KEY)
    storedColor = window.localStorage.getItem(APPEARANCE_COLOR_STORAGE_KEY)
    storedAccent = window.localStorage.getItem(APPEARANCE_ACCENT_STORAGE_KEY)
    storedCustom = window.localStorage.getItem(APPEARANCE_CUSTOM_ACCENT_STORAGE_KEY)
  } catch {
    // Browser storage can be unavailable in strict privacy contexts.
  }

  return {
    skin: normalizeSkin(storedSkin),
    color: normalizeColor(storedColor),
    accent: normalizeAccent(storedAccent),
    customAccent: normalizeHex(storedCustom) ?? DEFAULT_CUSTOM_ACCENT,
  }
}

export function applyAppearance(preference: AppearancePreference, persist = true): AppearancePreference {
  const normalized: AppearancePreference = {
    skin: normalizeSkin(preference.skin),
    color: normalizeColor(preference.color),
    accent: normalizeAccent(preference.accent),
    customAccent: normalizeHex(preference.customAccent) ?? DEFAULT_CUSTOM_ACCENT,
  }

  const root = document.documentElement
  const theme = resolveColorTheme(normalized.color)
  root.setAttribute('data-ui-skin', normalized.skin)
  root.setAttribute('data-theme', theme)
  root.setAttribute('data-color-preference', normalized.color)
  root.setAttribute('data-accent', normalized.accent)

  // A custom accent is computed per light/dark mode and set inline; presets
  // come from CSS, so clear any inline values left from a custom pick.
  if (normalized.accent === 'custom') {
    for (const [name, value] of Object.entries(customAccentVariables(normalized.customAccent, theme))) {
      root.style.setProperty(name, value)
    }
  } else {
    for (const name of CUSTOM_ACCENT_VARIABLES) root.style.removeProperty(name)
  }

  if (persist) {
    try {
      window.localStorage.setItem(APPEARANCE_SKIN_STORAGE_KEY, normalized.skin)
      window.localStorage.setItem(APPEARANCE_COLOR_STORAGE_KEY, normalized.color)
      window.localStorage.setItem(APPEARANCE_ACCENT_STORAGE_KEY, normalized.accent)
      window.localStorage.setItem(APPEARANCE_CUSTOM_ACCENT_STORAGE_KEY, normalized.customAccent)
    } catch {
      // Apply for current page even when persistence is unavailable.
    }
    window.dispatchEvent(new CustomEvent(APPEARANCE_EVENT, { detail: normalized }))
  }

  return normalized
}

let systemListenerInstalled = false

export function initializeAppearance(): AppearancePreference {
  const preference = getAppearancePreference()
  const applied = applyAppearance(preference, false)

  // Follow OS light/dark switches live when the user chose "System".
  if (!systemListenerInstalled && typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    systemListenerInstalled = true
    try {
      window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
        const current = getAppearancePreference()
        if (current.color === 'system') {
          applyAppearance(current, false)
        }
      })
    } catch {
      // Older browsers without addEventListener on MediaQueryList.
    }
  }

  return applied
}
