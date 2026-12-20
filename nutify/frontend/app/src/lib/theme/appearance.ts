export type InterfaceSkin = 'material' | 'classic' | 'next'
/** Resolved color mode applied to the document. */
export type ColorTheme = 'light' | 'dark'
/** What the user picked: a fixed mode or follow the operating system. */
export type ColorPreference = ColorTheme | 'system'
export type AccentColor = 'default' | 'blue' | 'violet' | 'emerald' | 'amber' | 'rose' | 'slate'

export type AppearancePreference = {
  skin: InterfaceSkin
  color: ColorPreference
  accent: AccentColor
}

export const ACCENT_OPTIONS: ReadonlyArray<{ id: AccentColor; label: string; swatch: string }> = [
  { id: 'default', label: 'Teal', swatch: '#2fb9a9' },
  { id: 'blue', label: 'Blue', swatch: '#3b82f6' },
  { id: 'violet', label: 'Violet', swatch: '#8b5cf6' },
  { id: 'emerald', label: 'Emerald', swatch: '#10b981' },
  { id: 'amber', label: 'Amber', swatch: '#f59e0b' },
  { id: 'rose', label: 'Rose', swatch: '#f43f5e' },
  { id: 'slate', label: 'Slate', swatch: '#64748b' },
]

export const APPEARANCE_SKIN_STORAGE_KEY = 'nutify.appearance.skin'
export const APPEARANCE_COLOR_STORAGE_KEY = 'theme'
export const APPEARANCE_ACCENT_STORAGE_KEY = 'nutify.appearance.accent'
export const APPEARANCE_EVENT = 'nutify:appearance-changed'

const ACCENT_IDS = new Set<string>(ACCENT_OPTIONS.map((option) => option.id))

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
    return { skin: DEFAULT_SKIN, color: 'dark', accent: 'default' }
  }

  let storedSkin: string | null = null
  let storedColor: string | null = null
  let storedAccent: string | null = null
  try {
    storedSkin = window.localStorage.getItem(APPEARANCE_SKIN_STORAGE_KEY)
    storedColor = window.localStorage.getItem(APPEARANCE_COLOR_STORAGE_KEY)
    storedAccent = window.localStorage.getItem(APPEARANCE_ACCENT_STORAGE_KEY)
  } catch {
    // Browser storage can be unavailable in strict privacy contexts.
  }

  return {
    skin: normalizeSkin(storedSkin),
    color: normalizeColor(storedColor),
    accent: normalizeAccent(storedAccent),
  }
}

export function applyAppearance(preference: AppearancePreference, persist = true): AppearancePreference {
  const normalized: AppearancePreference = {
    skin: normalizeSkin(preference.skin),
    color: normalizeColor(preference.color),
    accent: normalizeAccent(preference.accent),
  }

  const root = document.documentElement
  root.setAttribute('data-ui-skin', normalized.skin)
  root.setAttribute('data-theme', resolveColorTheme(normalized.color))
  root.setAttribute('data-color-preference', normalized.color)
  root.setAttribute('data-accent', normalized.accent)

  if (persist) {
    try {
      window.localStorage.setItem(APPEARANCE_SKIN_STORAGE_KEY, normalized.skin)
      window.localStorage.setItem(APPEARANCE_COLOR_STORAGE_KEY, normalized.color)
      window.localStorage.setItem(APPEARANCE_ACCENT_STORAGE_KEY, normalized.accent)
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
