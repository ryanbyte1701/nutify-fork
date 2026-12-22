import { useEffect, useRef, useState } from 'react'

import {
  ACCENT_OPTIONS,
  APPEARANCE_EVENT,
  DEFAULT_CUSTOM_ACCENT,
  applyAppearance,
  getAppearancePreference,
  type AccentColor,
  type AppearancePreference,
  type ColorPreference,
  type InterfaceSkin,
} from '../lib/theme/appearance'
import { normalizeHex } from '../lib/theme/customAccent'

// Material 3 is the default skin, so it is listed first.
const SKIN_OPTIONS: ReadonlyArray<{ id: InterfaceSkin; label: string; hint: string }> = [
  { id: 'material', label: 'Material 3', hint: 'Default' },
  { id: 'classic', label: 'Classic', hint: 'Stable UI' },
  { id: 'next', label: 'Next', hint: 'New design' },
]

export function AppearanceController() {
  const [appearance, setAppearance] = useState<AppearancePreference>(() => getAppearancePreference())
  const [open, setOpen] = useState(false)
  const controllerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (!controllerRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    const syncAppearance = () => setAppearance(getAppearancePreference())

    document.addEventListener('mousedown', closeOnOutsideClick)
    document.addEventListener('keydown', closeOnEscape)
    window.addEventListener(APPEARANCE_EVENT, syncAppearance as EventListener)
    window.addEventListener('storage', syncAppearance)

    return () => {
      document.removeEventListener('mousedown', closeOnOutsideClick)
      document.removeEventListener('keydown', closeOnEscape)
      window.removeEventListener(APPEARANCE_EVENT, syncAppearance as EventListener)
      window.removeEventListener('storage', syncAppearance)
    }
  }, [])

  const updateSkin = (skin: InterfaceSkin) => setAppearance(applyAppearance({ ...appearance, skin }))
  const updateColor = (color: ColorPreference) => setAppearance(applyAppearance({ ...appearance, color }))
  const updateAccent = (accent: AccentColor) => setAppearance(applyAppearance({ ...appearance, accent }))
  const updateCustomAccent = (value: string) => {
    const hex = normalizeHex(value)
    if (hex) setAppearance(applyAppearance({ ...appearance, accent: 'custom', customAccent: hex }))
  }
  const [hexDraft, setHexDraft] = useState(appearance.customAccent)
  useEffect(() => setHexDraft(appearance.customAccent), [appearance.customAccent])
  const customActive = appearance.accent === 'custom'

  return (
    <div ref={controllerRef} className="appearance-controller">
      <button
        className="theme-toggle"
        type="button"
        onClick={() => setOpen((current) => !current)}
        title="Appearance"
        aria-label="Open appearance settings"
        aria-expanded={open}
        aria-haspopup="dialog"
      >
        <i className="fas fa-palette" aria-hidden="true" />
      </button>

      {open ? (
        <div className="appearance-popover" role="dialog" aria-label="Appearance settings">
          <div className="appearance-heading">
            <span><i className="fas fa-layer-group" aria-hidden="true" /> Appearance</span>
            <small>Browser preference</small>
          </div>

          <fieldset className="appearance-group">
            <legend>Interface</legend>
            <div className="appearance-options appearance-skins">
              {SKIN_OPTIONS.map((option) => (
                <button
                  key={option.id}
                  className={appearance.skin === option.id ? 'active' : ''}
                  type="button"
                  aria-pressed={appearance.skin === option.id}
                  onClick={() => updateSkin(option.id)}
                >
                  <strong>{option.label}</strong>
                  <small>{option.hint}</small>
                </button>
              ))}
            </div>
          </fieldset>

          <fieldset className="appearance-group">
            <legend>Color</legend>
            <div className="appearance-options appearance-colors">
              <button className={appearance.color === 'light' ? 'active' : ''} type="button" onClick={() => updateColor('light')}>
                <i className="fas fa-sun" aria-hidden="true" /> Light
              </button>
              <button className={appearance.color === 'dark' ? 'active' : ''} type="button" onClick={() => updateColor('dark')}>
                <i className="fas fa-moon" aria-hidden="true" /> Dark
              </button>
              <button className={appearance.color === 'system' ? 'active' : ''} type="button" onClick={() => updateColor('system')}>
                <i className="fas fa-circle-half-stroke" aria-hidden="true" /> Auto
              </button>
            </div>
          </fieldset>

          <fieldset className="appearance-group">
            <legend>Accent</legend>
            <div className="appearance-accents" role="radiogroup" aria-label="Accent color">
              {ACCENT_OPTIONS.map((option) => (
                <button
                  key={option.id}
                  type="button"
                  role="radio"
                  aria-checked={appearance.accent === option.id}
                  className={appearance.accent === option.id ? 'active' : ''}
                  title={option.label}
                  onClick={() => updateAccent(option.id)}
                >
                  <span className="accent-swatch" style={{ background: option.swatch }} aria-hidden="true" />
                  <span className="sr-only">{option.label}</span>
                </button>
              ))}
              <label
                className={`appearance-custom-swatch ${customActive ? 'active' : ''}`}
                title="Custom colour"
              >
                <span
                  className="accent-swatch accent-swatch-custom"
                  style={customActive ? { background: appearance.customAccent } : undefined}
                  aria-hidden="true"
                >
                  {customActive ? null : <i className="fas fa-eye-dropper" />}
                </span>
                <input
                  type="color"
                  aria-label="Pick a custom accent colour"
                  value={appearance.customAccent || DEFAULT_CUSTOM_ACCENT}
                  onChange={(event) => updateCustomAccent(event.target.value)}
                />
              </label>
            </div>
            <div className="appearance-custom-row">
              <label htmlFor="appearance-custom-hex">Custom</label>
              <input
                id="appearance-custom-hex"
                type="text"
                inputMode="text"
                spellCheck={false}
                maxLength={7}
                placeholder="#ff6b35"
                value={hexDraft}
                onChange={(event) => {
                  setHexDraft(event.target.value)
                  if (normalizeHex(event.target.value)) updateCustomAccent(event.target.value)
                }}
                onBlur={() => setHexDraft(appearance.customAccent)}
              />
              <span className="appearance-custom-name">
                {customActive ? 'In use' : ACCENT_OPTIONS.find((option) => option.id === appearance.accent)?.label ?? ''}
              </span>
            </div>
          </fieldset>
        </div>
      ) : null}
    </div>
  )
}
