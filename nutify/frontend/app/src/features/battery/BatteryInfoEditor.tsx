/**
 * Modal editor for user-defined battery information (#184). Admin only.
 */

import { useState } from 'react'

import '../../design-system/features-extra.css'
import {
  BatteryOverrideError,
  COMMON_BATTERY_TYPES,
  type BatteryInfo,
  type BatteryOverrideInput,
} from './batteryInfo'

type BatteryInfoEditorProps = {
  info: BatteryInfo
  onSave: (input: BatteryOverrideInput) => Promise<void>
  onClose: () => void
}

function todayIso(): string {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

export function BatteryInfoEditor({ info, onSave, onClose }: BatteryInfoEditorProps) {
  const [form, setForm] = useState<BatteryOverrideInput>({
    battery_type: info.override.battery_type ?? '',
    install_date: info.override.install_date ?? '',
    mfr_date: info.override.mfr_date ?? '',
  })
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const maxDate = todayIso()

  const submit = async (input: BatteryOverrideInput) => {
    setSaving(true)
    setErrors({})
    setMessage('')
    try {
      await onSave(input)
      onClose()
    } catch (error) {
      if (error instanceof BatteryOverrideError) {
        setErrors(error.fields)
      }
      setMessage(error instanceof Error ? error.message : 'Could not save')
    } finally {
      setSaving(false)
    }
  }

  const nutHint = (key: keyof BatteryOverrideInput) => {
    const nutValue = info.fields[key].nut_value
    return nutValue ? `UPS reports: ${nutValue}` : 'Not reported by the UPS'
  }

  return (
    <div className="modal" style={{ display: 'block' }} onClick={(event) => event.target === event.currentTarget && onClose()}>
      <div className="modal-content battery_info_modal" role="dialog" aria-modal="true" aria-labelledby="batteryInfoTitle">
        <div className="modal-header">
          <h3 id="batteryInfoTitle">Battery information</h3>
        </div>
        <form
          className="modal-body battery_info_form"
          onSubmit={(event) => {
            event.preventDefault()
            void submit(form)
          }}
        >
          <p className="card_subtitle">
            Values you set here replace what the UPS reports on this page. Leave a field empty to use the UPS value.
          </p>

          <label className="options_form_group">
            <span className="options_form_label">Battery type</span>
            <input
              className="options_input"
              list="batteryTypeOptions"
              maxLength={64}
              value={form.battery_type}
              placeholder={info.fields.battery_type.nut_value ?? 'e.g. PbAc, LiFePO4'}
              onChange={(event) => setForm((current) => ({ ...current, battery_type: event.target.value }))}
            />
            <datalist id="batteryTypeOptions">
              {COMMON_BATTERY_TYPES.map((type) => (
                <option key={type} value={type} />
              ))}
            </datalist>
            <small className="battery_info_hint">{errors.battery_type ?? nutHint('battery_type')}</small>
          </label>

          <label className="options_form_group">
            <span className="options_form_label">Installed on</span>
            <input
              className="options_input"
              type="date"
              max={maxDate}
              value={form.install_date}
              onChange={(event) => setForm((current) => ({ ...current, install_date: event.target.value }))}
            />
            <small className="battery_info_hint">
              {errors.install_date ?? `${nutHint('install_date')}. Used for the battery age.`}
            </small>
          </label>

          <label className="options_form_group">
            <span className="options_form_label">Manufactured on</span>
            <input
              className="options_input"
              type="date"
              max={maxDate}
              value={form.mfr_date}
              onChange={(event) => setForm((current) => ({ ...current, mfr_date: event.target.value }))}
            />
            <small className="battery_info_hint">{errors.mfr_date ?? nutHint('mfr_date')}</small>
          </label>

          {message ? <div className="options_alert danger">{message}</div> : null}

          <div className="battery_info_actions">
            <button
              type="button"
              className="options_btn options_btn_secondary"
              disabled={saving}
              onClick={() => void submit({ battery_type: '', install_date: '', mfr_date: '' })}
            >
              Use UPS values
            </button>
            <span className="battery_info_actions_spacer" />
            <button type="button" className="options_btn options_btn_secondary" disabled={saving} onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="options_btn options_btn_primary" disabled={saving}>
              {saving ? 'Saving...' : 'Save'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
