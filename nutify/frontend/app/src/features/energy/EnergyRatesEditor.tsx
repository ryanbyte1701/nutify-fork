/**
 * Time-of-use rate schedule editor (#202).
 *
 * Rendered in Settings -> Power & Energy below the flat PowerFlow price.
 */

import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import '../../design-system/energy-extra.css'
import { getEnergyRates, saveEnergyRates, type RateRule } from './energyRatesApi'
import {
  DAY_LABELS,
  MAX_RULES,
  MONTH_LABELS,
  buildDayTimeline,
  draftFromRule,
  draftsToRules,
  formatMinute,
  localDateParts,
  newDraft,
  type RuleDraft,
  type TimelineSegment,
} from './rateSchedule'

type Props = {
  targetId: number | null
  enabled: boolean
}

type AlertState = { tone: 'success' | 'danger'; text: string } | null

function formatPrice(value: number): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 6, useGrouping: false })
}

export function RateTimeline({
  segments,
  currencySymbol,
  nowMinute,
}: {
  segments: TimelineSegment[]
  currencySymbol: string
  nowMinute: number | null
}) {
  return (
    <div className="tou_timeline" role="img" aria-label="Today's rate timeline">
      <div className="tou_timeline__bar">
        {segments.map((segment) => {
          const width = ((segment.endMinute - segment.startMinute) / 1440) * 100
          const tone = segment.ruleIndex === null ? 'flat' : String(segment.ruleIndex % 8)
          return (
            <div
              key={`${segment.startMinute}-${segment.endMinute}`}
              className={`tou_timeline__seg tou_tone--${tone}`}
              style={{ width: `${width}%` }}
              title={`${formatMinute(segment.startMinute)}–${formatMinute(segment.endMinute)} · ${segment.name} · ${currencySymbol}${formatPrice(segment.price)}/kWh`}
            >
              {width >= 9 ? <span>{segment.name}</span> : null}
            </div>
          )
        })}
        {nowMinute !== null ? (
          <div className="tou_timeline__now" style={{ left: `${(nowMinute / 1440) * 100}%` }} aria-hidden="true" />
        ) : null}
      </div>
      <div className="tou_timeline__axis" aria-hidden="true">
        {['00', '06', '12', '18', '24'].map((tick) => (
          <span key={tick}>{tick}:00</span>
        ))}
      </div>
      <ul className="tou_timeline__legend">
        {segments.map((segment) => (
          <li key={`legend-${segment.startMinute}`}>
            <i className={`tou_swatch tou_tone--${segment.ruleIndex === null ? 'flat' : segment.ruleIndex % 8}`} aria-hidden="true" />
            <span className="tou_legend_time">
              {formatMinute(segment.startMinute)}–{formatMinute(segment.endMinute)}
            </span>
            <span className="tou_legend_name">{segment.name}</span>
            <span className="tou_legend_price">
              {currencySymbol}
              {formatPrice(segment.price)}/kWh
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function ChipGroup({
  labels,
  values,
  offset = 0,
  onToggle,
  name,
}: {
  labels: string[]
  values: number[]
  offset?: number
  onToggle: (value: number) => void
  name: string
}) {
  return (
    <div className="tou_chips" role="group" aria-label={name}>
      {labels.map((label, index) => {
        const value = index + offset
        const active = values.includes(value)
        return (
          <button
            key={label}
            type="button"
            className={`tou_chip${active ? ' tou_chip--active' : ''}`}
            aria-pressed={active}
            onClick={() => onToggle(value)}
          >
            {label}
          </button>
        )
      })}
    </div>
  )
}

export function EnergyRatesEditor({ targetId, enabled }: Props) {
  const queryClient = useQueryClient()
  const [drafts, setDrafts] = useState<RuleDraft[]>([])
  const [alert, setAlert] = useState<AlertState>(null)

  const ratesQuery = useQuery({
    queryKey: ['energy', 'rates', targetId],
    queryFn: () => getEnergyRates(targetId),
    enabled,
  })

  const serverRules = ratesQuery.data?.rules
  useEffect(() => {
    setDrafts((serverRules ?? []).map((rule, index) => draftFromRule(rule, index)))
  }, [serverRules])

  const flatPrice = ratesQuery.data?.flat_price ?? 0
  const currencySymbol = ratesQuery.data?.currency_symbol || ratesQuery.data?.currency || ''
  const timezone = ratesQuery.data?.timezone || 'UTC'

  const { rules: validRules, errors } = useMemo(() => draftsToRules(drafts), [drafts])
  const today = useMemo(() => localDateParts(timezone), [timezone])
  const timeline = useMemo(() => buildDayTimeline(validRules, today, flatPrice), [validRules, today, flatPrice])
  const dirty = useMemo(
    () => JSON.stringify(validRules) !== JSON.stringify(serverRules ?? []) || Object.keys(errors).length > 0,
    [errors, serverRules, validRules],
  )

  const saveMutation = useMutation({
    mutationFn: (rules: RateRule[]) => saveEnergyRates(rules, targetId),
    onSuccess: async (payload) => {
      setAlert({ tone: 'success', text: payload.rules.length ? 'Time-of-use rates saved.' : 'Time-of-use rates cleared; the flat price applies.' })
      queryClient.setQueryData(['energy', 'rates', targetId], payload)
      await queryClient.invalidateQueries({ queryKey: ['energy'] })
    },
    onError: (error: unknown) => {
      setAlert({ tone: 'danger', text: error instanceof Error ? error.message : 'Unable to save time-of-use rates' })
    },
  })

  const updateDraft = (id: string, patch: Partial<RuleDraft>) => {
    setDrafts((current) => current.map((draft) => (draft.id === id ? { ...draft, ...patch } : draft)))
  }
  const toggleValue = (list: number[], value: number) =>
    list.includes(value) ? list.filter((item) => item !== value) : [...list, value]

  const onSave = () => {
    if (Object.keys(errors).length > 0) {
      setAlert({ tone: 'danger', text: 'Fix the highlighted rates before saving.' })
      return
    }
    saveMutation.mutate(validRules)
  }

  const disabled = !enabled || ratesQuery.isLoading || saveMutation.isPending

  return (
    <div className="combined_card tou_card">
      <div className="card_header">
        <div className="notification_header">
          <h2>Time-of-use rates</h2>
          <div className="options_nutify_actions">
            <button
              type="button"
              className="options_btn options_btn_secondary"
              disabled={disabled || drafts.length >= MAX_RULES}
              onClick={() => setDrafts((current) => [...current, newDraft(current.length, flatPrice)])}
            >
              <i className="fas fa-plus" /> Add rate
            </button>
            <button
              type="button"
              className="options_btn options_btn_secondary"
              disabled={disabled || !dirty}
              onClick={() => {
                setDrafts((serverRules ?? []).map((rule, index) => draftFromRule(rule, index)))
                setAlert(null)
              }}
            >
              <i className="fas fa-undo" /> Reset
            </button>
            <button type="button" className="options_btn options_btn_primary" disabled={disabled || !dirty} onClick={onSave}>
              <i className="fas fa-save" /> {saveMutation.isPending ? 'Saving...' : 'Save rates'}
            </button>
          </div>
        </div>
        <p className="card_subtitle">
          Optional peak/off-peak and seasonal prices, matched on the UPS local time ({timezone}). The highest priority
          matching rate wins; outside every rate the flat price ({currencySymbol}
          {formatPrice(flatPrice)}/kWh) applies. A window like 22:00–06:00 continues into the next morning; equal start
          and end means the whole day.
        </p>
      </div>

      {!enabled ? (
        <p className="card_subtitle">Select a UPS from the TopBar target menu to edit its rates.</p>
      ) : (
        <>
          <section className="tou_preview" aria-label="Today's rates">
            <h3 className="tou_heading">Today</h3>
            <RateTimeline segments={timeline} currencySymbol={currencySymbol} nowMinute={today.minute} />
          </section>

          {drafts.length === 0 ? (
            <p className="tou_empty">No time-of-use rates yet. Add one to price peak, off-peak or seasonal hours differently.</p>
          ) : (
            <ol className="tou_rules">
              {drafts.map((draft, index) => {
                const error = errors[draft.id]
                const tone = index % 8
                return (
                  <li key={draft.id} className={`tou_rule${error ? ' tou_rule--invalid' : ''}`}>
                    <div className="tou_rule__head">
                      <i className={`tou_swatch tou_tone--${tone}`} aria-hidden="true" />
                      <label className="tou_field tou_field--name">
                        <span>Name</span>
                        <input
                          className="options_input"
                          value={draft.name}
                          maxLength={40}
                          onChange={(event) => updateDraft(draft.id, { name: event.target.value })}
                        />
                      </label>
                      <button
                        type="button"
                        className="tou_remove"
                        onClick={() => setDrafts((current) => current.filter((item) => item.id !== draft.id))}
                        aria-label={`Remove ${draft.name || `rate ${index + 1}`}`}
                        title="Remove rate"
                      >
                        <i className="fas fa-trash" aria-hidden="true" />
                      </button>
                    </div>
                    <div className="tou_rule__grid">
                      <label className="tou_field">
                        <span>Price</span>
                        <div className="input-with-icon">
                          <input
                            type="number"
                            className="options_input"
                            inputMode="decimal"
                            step="any"
                            min="0"
                            aria-label={`Price in ${currencySymbol} per kWh`}
                            value={draft.price}
                            onChange={(event) => updateDraft(draft.id, { price: event.target.value })}
                          />
                          <span>{currencySymbol}/kWh</span>
                        </div>
                      </label>
                      <label className="tou_field">
                        <span>From</span>
                        <input
                          type="time"
                          className="options_input"
                          value={draft.startTime}
                          onChange={(event) => updateDraft(draft.id, { startTime: event.target.value })}
                        />
                      </label>
                      <label className="tou_field">
                        <span>To</span>
                        <input
                          type="time"
                          className="options_input"
                          value={draft.endTime === '24:00' ? '00:00' : draft.endTime}
                          onChange={(event) => updateDraft(draft.id, { endTime: event.target.value })}
                        />
                      </label>
                      <label className="tou_field">
                        <span>Priority</span>
                        <input
                          type="number"
                          className="options_input"
                          step={1}
                          min={-1000}
                          max={1000}
                          value={draft.priority}
                          onChange={(event) => updateDraft(draft.id, { priority: event.target.value })}
                        />
                      </label>
                    </div>
                    <div className="tou_field">
                      <span>Days</span>
                      <ChipGroup
                        name="Days of week"
                        labels={DAY_LABELS}
                        values={draft.days}
                        onToggle={(value) => updateDraft(draft.id, { days: toggleValue(draft.days, value) })}
                      />
                    </div>
                    <div className="tou_field">
                      <span>Months {draft.months.length === 0 ? <em>(all year)</em> : null}</span>
                      <ChipGroup
                        name="Months"
                        labels={MONTH_LABELS}
                        values={draft.months}
                        offset={1}
                        onToggle={(value) => updateDraft(draft.id, { months: toggleValue(draft.months, value) })}
                      />
                    </div>
                    {error ? <p className="tou_error">{error}</p> : null}
                  </li>
                )
              })}
            </ol>
          )}
        </>
      )}

      <div className={`options_alert ${alert ? '' : 'hidden'}`} role="status">
        {alert ? alert.text : ''}
      </div>
    </div>
  )
}
