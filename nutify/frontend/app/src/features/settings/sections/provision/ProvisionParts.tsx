/**
 * Provision parts.
 *
 * Presentational pieces of the "Provision NUT Server" settings section:
 * copy button, step list, job log, UPS picker, config preview and result.
 */

import { useMemo, useState } from 'react'

import {
  copyText,
  type PreviewFile,
  type ProvisionCredentials,
  type ProvisionJob,
  type ProvisionJobSummary,
  type ProvisionLogEntry,
  type ProvisionOptions,
  type ProvisionStep,
  type UpsCandidate,
} from './provisionApi'

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [state, setState] = useState<'idle' | 'ok' | 'fail'>('idle')
  return (
    <button
      type="button"
      className="options_btn options_btn_secondary provision-copy"
      onClick={async () => {
        const ok = await copyText(text)
        setState(ok ? 'ok' : 'fail')
        window.setTimeout(() => setState('idle'), 1800)
      }}
    >
      <i className={`fas ${state === 'ok' ? 'fa-check' : 'fa-copy'}`} aria-hidden="true" />{' '}
      {state === 'ok' ? 'Copied' : state === 'fail' ? 'Copy failed' : label}
    </button>
  )
}

const STEP_ICONS: Record<ProvisionStep['status'], string> = {
  pending: 'fa-circle',
  running: 'fa-spinner fa-spin',
  waiting: 'fa-hand-paper',
  done: 'fa-check-circle',
  skipped: 'fa-minus-circle',
  warning: 'fa-exclamation-triangle',
  failed: 'fa-times-circle',
}

export function StepList({ steps }: { steps: ProvisionStep[] }) {
  return (
    <ol className="provision-steps">
      {steps.map((step) => (
        <li key={step.id} className={`provision-step provision-step--${step.status}`}>
          <i className={`fas ${STEP_ICONS[step.status]} provision-step__icon`} aria-hidden="true" />
          <div className="provision-step__body">
            <span className="provision-step__label">{step.label}</span>
            <span className="provision-sr">({step.status})</span>
            {step.message ? <span className="provision-step__message">{step.message}</span> : null}
          </div>
        </li>
      ))}
    </ol>
  )
}

export function LogView({ entries, open, onToggle }: { entries: ProvisionLogEntry[]; open: boolean; onToggle: () => void }) {
  const tail = useMemo(() => entries.slice(-400), [entries])
  return (
    <div className="provision-log">
      <button type="button" className="options_btn options_btn_secondary" onClick={onToggle} aria-expanded={open}>
        <i className={`fas ${open ? 'fa-chevron-up' : 'fa-chevron-down'}`} aria-hidden="true" /> {open ? 'Hide' : 'Show'} log ({entries.length} lines)
      </button>
      {open ? (
        <pre className="provision-log__body" aria-live="polite">
          {tail.map((entry, index) => (
            <span key={`${entry.ts}-${index}`} className={`provision-log__line provision-log__line--${entry.level}`}>
              {entry.message}
              {'\n'}
            </span>
          ))}
        </pre>
      ) : null}
    </div>
  )
}

function candidateTitle(candidate: UpsCandidate): string {
  return [candidate.vendor, candidate.product].filter(Boolean).join(' ') || 'UPS'
}

export function UpsPicker({ candidates, busy, onPick }: { candidates: UpsCandidate[]; busy: boolean; onPick: (index: number) => void }) {
  return (
    <div className="provision-pick">
      <p className="card_subtitle">More than one UPS is plugged into the Pi. Pick the one to configure:</p>
      <div className="provision-pick__list">
        {candidates.map((candidate, index) => (
          <button
            key={`${candidate.vendorid}-${candidate.productid}-${candidate.serial}-${index}`}
            type="button"
            className="provision-pick__item"
            disabled={busy}
            onClick={() => onPick(index)}
          >
            <strong>{candidateTitle(candidate)}</strong>
            <span>
              {candidate.vendorid}:{candidate.productid} · {candidate.driver}
              {candidate.serial ? ` · serial ${candidate.serial}` : ''}
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

type PreviewProps = {
  job: ProvisionJob
  files: PreviewFile[]
  revealed: boolean
  busy: boolean
  onReveal: (reveal: boolean) => void
  onUpdate: (options: Partial<ProvisionOptions>) => void
  onApply: (sudoPassword: string) => void
  onCancel: () => void
}

export function PreviewPanel({ job, files, revealed, busy, onReveal, onUpdate, onApply, onCancel }: PreviewProps) {
  const [activePath, setActivePath] = useState(files[0]?.path ?? '')
  const [sudoPassword, setSudoPassword] = useState('')
  const [draft, setDraft] = useState(() => ({
    pollinterval: job.options.pollinterval,
    maxage: job.options.maxage,
    listen_address: job.options.listen_address,
    apc_ignorelb: job.options.apc_ignorelb ?? job.apc_quirk_default,
    apc_charge_low: job.options.apc_charge_low,
    apc_runtime_low: job.options.apc_runtime_low,
  }))
  const active = files.find((file) => file.path === activePath) ?? files[0]
  const isApc = job.options.vendorid === '051d'

  return (
    <div className="provision-preview">
      <div className="provision-tune">
        <label>
          <span>Poll interval (s)</span>
          <input className="options_input" type="number" min={1} max={60} value={draft.pollinterval}
            onChange={(e) => setDraft((d) => ({ ...d, pollinterval: Number(e.target.value) }))} />
        </label>
        <label>
          <span>MAXAGE (s)</span>
          <input className="options_input" type="number" min={5} max={600} value={draft.maxage}
            onChange={(e) => setDraft((d) => ({ ...d, maxage: Number(e.target.value) }))} />
        </label>
        <label>
          <span>Listen address</span>
          <input className="options_input" value={draft.listen_address}
            onChange={(e) => setDraft((d) => ({ ...d, listen_address: e.target.value }))} />
        </label>
        <label className="provision-check">
          <input type="checkbox" checked={draft.apc_ignorelb}
            onChange={(e) => setDraft((d) => ({ ...d, apc_ignorelb: e.target.checked }))} />
          <span>Low-battery quirk (ignorelb + overrides){isApc ? ' — recommended for APC' : ''}</span>
        </label>
        {draft.apc_ignorelb ? (
          <>
            <label>
              <span>Low battery charge (%)</span>
              <input className="options_input" type="number" min={5} max={95} value={draft.apc_charge_low}
                onChange={(e) => setDraft((d) => ({ ...d, apc_charge_low: Number(e.target.value) }))} />
            </label>
            <label>
              <span>Low battery runtime (s)</span>
              <input className="options_input" type="number" min={30} max={3600} value={draft.apc_runtime_low}
                onChange={(e) => setDraft((d) => ({ ...d, apc_runtime_low: Number(e.target.value) }))} />
            </label>
          </>
        ) : null}
        <div className="provision-tune__actions">
          <button type="button" className="options_btn options_btn_secondary" disabled={busy} onClick={() => onUpdate(draft)}>
            <i className="fas fa-sync" aria-hidden="true" /> Regenerate preview
          </button>
        </div>
      </div>

      <div className="provision-tabs" role="tablist" aria-label="Generated files">
        {files.map((file) => (
          <button
            key={file.path}
            type="button"
            role="tab"
            aria-selected={file.path === active?.path}
            className={`provision-tab${file.path === active?.path ? ' is-active' : ''}`}
            onClick={() => setActivePath(file.path)}
          >
            {file.path.split('/').pop()}
          </button>
        ))}
      </div>
      {active ? (
        <div className="provision-file" role="tabpanel">
          <div className="provision-file__meta">
            <code>{active.path}</code>
            <span>
              {active.owner}:{active.group} {active.mode}
            </span>
          </div>
          <pre className="provision-code">{active.content}</pre>
        </div>
      ) : null}

      <div className="provision-actions">
        <label className="provision-check">
          <input type="checkbox" checked={revealed} onChange={(e) => onReveal(e.target.checked)} />
          <span>Reveal generated passwords</span>
        </label>
        {job.needs_sudo_password ? (
          <input
            className="options_input provision-inline-input"
            type="password"
            autoComplete="off"
            placeholder="sudo password (not stored)"
            value={sudoPassword}
            onChange={(e) => setSudoPassword(e.target.value)}
          />
        ) : null}
        <button
          type="button"
          className="options_btn options_btn_primary"
          disabled={busy || (job.needs_sudo_password && !sudoPassword)}
          onClick={() => onApply(sudoPassword)}
        >
          <i className="fas fa-play" aria-hidden="true" /> Apply to {job.host}
        </button>
        <button type="button" className="options_btn options_btn_secondary" disabled={busy} onClick={onCancel}>
          <i className="fas fa-times" aria-hidden="true" /> Cancel
        </button>
      </div>
      <p className="provision-note">
        Existing files are backed up to <code>/etc/nut/backup-&lt;timestamp&gt;/</code> on the Pi before anything is replaced.
      </p>
    </div>
  )
}

const CREDENTIAL_ROWS: Array<{ user: keyof ProvisionCredentials; pass: keyof ProvisionCredentials; role: string }> = [
  { user: 'admin_username', pass: 'admin_password', role: 'Admin (instcmds ALL, SET/FSD, local upsmon primary)' },
  { user: 'monitor_username', pass: 'monitor_password', role: 'Monitor (upsmon secondary, e.g. other clients)' },
  { user: 'recovery_username', pass: 'recovery_password', role: 'Recovery (driver.reload only; for stale-data recovery)' },
]

export function ResultPanel({
  job,
  credentials,
  revealed,
  onReveal,
}: {
  job: ProvisionJob
  credentials: ProvisionCredentials | undefined
  revealed: boolean
  onReveal: (reveal: boolean) => void
}) {
  const result = job.result
  return (
    <div className="provision-result">
      <div className="provision-result__grid">
        <div className={`provision-badge ${result.remote_status ? 'is-ok' : 'is-bad'}`}>
          <i className="fas fa-microchip" aria-hidden="true" /> On the Pi: <strong>{result.remote_status || 'unknown'}</strong>
        </div>
        <div className={`provision-badge ${result.local_ok ? 'is-ok' : 'is-warn'}`}>
          <i className="fas fa-network-wired" aria-hidden="true" /> From Nutify:{' '}
          <strong>{result.local_ok ? 'reachable' : 'not reachable'}</strong>
        </div>
      </div>
      {!result.local_ok && result.local_output ? (
        <p className="provision-warning">
          {result.local_output} — the Pi answers locally, so allow TCP {job.options.nut_port} from this Nutify host to {job.host}
          {' '}(firewall / VLAN rule).
        </p>
      ) : null}
      {result.target ? (
        <p>
          <i className="fas fa-plus-circle" aria-hidden="true" /> Added Multi-NUT target <strong>{result.target.name}</strong> (
          {result.target.ups_name}@{result.target.host}:{result.target.port}).
        </p>
      ) : result.register_hint ? (
        <p className="provision-warning">{result.register_hint}</p>
      ) : null}
      {result.backup_dir ? (
        <p className="provision-note">
          Previous files backed up to <code>{result.backup_dir}</code>.
        </p>
      ) : null}

      {credentials ? (
        <>
          <div className="provision-result__head">
            <h4>Generated NUT accounts</h4>
            <label className="provision-check">
              <input type="checkbox" checked={revealed} onChange={(e) => onReveal(e.target.checked)} />
              <span>Reveal</span>
            </label>
          </div>
          <div className="provision-creds">
            {CREDENTIAL_ROWS.map((row) => (
              <div key={row.user} className="provision-cred">
                <div className="provision-cred__role">{row.role}</div>
                <div className="provision-cred__values">
                  <code>{credentials[row.user]}</code>
                  <code>{credentials[row.pass]}</code>
                  {revealed ? <CopyButton text={credentials[row.pass]} label="Copy password" /> : null}
                </div>
              </div>
            ))}
          </div>
          <p className="provision-note">
            Store these in your password manager. They are also kept encrypted in Nutify's job history so the stale-data
            recovery can use the recovery account.
          </p>
        </>
      ) : null}
    </div>
  )
}

const STATUS_ICONS: Record<ProvisionJobSummary['status'], string> = {
  running: 'fa-spinner fa-spin',
  waiting: 'fa-hand-paper',
  succeeded: 'fa-check-circle',
  failed: 'fa-times-circle',
  cancelled: 'fa-ban',
}

export function JobHistory({ jobs, onOpen }: { jobs: ProvisionJobSummary[]; onOpen: (id: string) => void }) {
  if (jobs.length === 0) {
    return <p className="provision-note">No provisioning jobs yet.</p>
  }
  return (
    <ul className="provision-history">
      {jobs.map((job) => (
        <li key={job.id}>
          <button type="button" className="provision-history__item" onClick={() => onOpen(job.id)}>
            <i className={`fas ${STATUS_ICONS[job.status] ?? 'fa-circle'} provision-history__icon provision-history__icon--${job.status}`} aria-hidden="true" />
            <span className="provision-history__main">
              <strong>{job.ups_name || 'UPS'}</strong> on {job.ssh_user}@{job.host}
            </span>
            <span className="provision-history__meta">
              {job.status}
              {job.waiting_for ? ` (${job.waiting_for.replace('_', ' ')})` : ''} · {new Date(job.created_at).toLocaleString()}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}
