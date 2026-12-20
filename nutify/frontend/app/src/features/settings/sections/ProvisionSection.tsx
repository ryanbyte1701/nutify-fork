/**
 * Provision NUT Server section.
 *
 * Step-by-step setup of a Raspberry Pi (Raspberry Pi OS / Debian) as a NUT
 * server over SSH: Nutify's key -> host + fingerprint confirmation -> live job
 * progress -> UPS pick -> config preview/apply -> verification and accounts.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import '../../../design-system/provision.css'
import {
  continueJob,
  getHostKey,
  getJob,
  getSshKey,
  listJobs,
  startJob,
  type ContinuePayload,
  type HostKeyInfo,
  type ProvisionJob,
  type ProvisionJobSummary,
  type ProvisionOptions,
  type SshKeyInfo,
} from './provision/provisionApi'
import { CopyButton, JobHistory, LogView, PreviewPanel, ResultPanel, StepList, UpsPicker } from './provision/ProvisionParts'

type FormState = {
  host: string
  port: string
  ssh_user: string
  ups_name: string
  description: string
  sudo_password: string
  ssh_password: string
  vendorid: string
  productid: string
  nut_port: string
  target_name: string
  install_watchdog: boolean
  install_udev_rule: boolean
  register_target: boolean
}

const EMPTY_FORM: FormState = {
  host: '',
  port: '22',
  ssh_user: '',
  ups_name: '',
  description: '',
  sudo_password: '',
  ssh_password: '',
  vendorid: '',
  productid: '',
  nut_port: '3493',
  target_name: '',
  install_watchdog: true,
  install_udev_rule: true,
  register_target: true,
}

const POLL_MS = 1500

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

export function ProvisionSection() {
  const [sshKey, setSshKey] = useState<SshKeyInfo | null>(null)
  const [keyError, setKeyError] = useState('')
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [hostKey, setHostKey] = useState<HostKeyInfo | null>(null)
  const [hostKeyError, setHostKeyError] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [job, setJob] = useState<ProvisionJob | null>(null)
  const [revealedJob, setRevealedJob] = useState<ProvisionJob | null>(null)
  const [history, setHistory] = useState<ProvisionJobSummary[]>([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [logOpen, setLogOpen] = useState(false)
  const progressRef = useRef<HTMLDivElement | null>(null)

  const refreshHistory = useCallback(async () => {
    try {
      setHistory(await listJobs())
    } catch {
      // history is optional
    }
  }, [])

  useEffect(() => {
    getSshKey()
      .then(setSshKey)
      .catch((error: unknown) => setKeyError(errorText(error, 'Could not load the SSH key')))
    void refreshHistory()
  }, [refreshHistory])

  // Poll while the job runs in the background.
  const jobId = job?.id
  const jobRunning = job?.status === 'running'
  useEffect(() => {
    if (!jobId || !jobRunning) {
      return undefined
    }
    let cancelled = false
    const timer = window.setInterval(async () => {
      try {
        const next = await getJob(jobId)
        if (!cancelled) {
          setJob(next)
          if (next.status !== 'running') {
            void refreshHistory()
          }
        }
      } catch (error) {
        if (!cancelled) setStatus(errorText(error, 'Lost contact with the job'))
      }
    }, POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [jobId, jobRunning, refreshHistory])

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((previous) => ({ ...previous, [key]: value }))
    if (key === 'host' || key === 'port') {
      setHostKey(null)
      setConfirmed(false)
      setHostKeyError('')
    }
  }

  const fetchFingerprint = async () => {
    setBusy(true)
    setHostKeyError('')
    setHostKey(null)
    setConfirmed(false)
    try {
      setHostKey(await getHostKey(form.host.trim(), Number(form.port) || 22))
    } catch (error) {
      setHostKeyError(errorText(error, 'Could not read the host key'))
    } finally {
      setBusy(false)
    }
  }

  const start = async () => {
    if (!hostKey) return
    setBusy(true)
    setStatus('')
    setRevealedJob(null)
    try {
      const options: Partial<ProvisionOptions> = {
        ups_name: form.ups_name.trim(),
        description: form.description.trim(),
        nut_port: Number(form.nut_port) || 3493,
        install_watchdog: form.install_watchdog,
        install_udev_rule: form.install_udev_rule,
        register_target: form.register_target,
      }
      if (form.vendorid.trim() || form.productid.trim()) {
        options.vendorid = form.vendorid.trim()
        options.productid = form.productid.trim()
      }
      if (form.target_name.trim()) options.target_name = form.target_name.trim()
      const created = await startJob({
        host: form.host.trim(),
        port: Number(form.port) || 22,
        ssh_user: form.ssh_user.trim(),
        confirmed_fingerprint: hostKey.fingerprint,
        sudo_password: form.sudo_password || undefined,
        ssh_password: form.ssh_password || undefined,
        options,
      })
      // Secrets are for this run only: clear them from the form immediately.
      setForm((previous) => ({ ...previous, sudo_password: '', ssh_password: '' }))
      setJob(created)
      void refreshHistory()
      window.setTimeout(() => progressRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
    } catch (error) {
      setStatus(errorText(error, 'Could not start the job'))
    } finally {
      setBusy(false)
    }
  }

  const sendContinue = async (body: ContinuePayload) => {
    if (!job) return
    setBusy(true)
    setStatus('')
    try {
      const next = await continueJob(job.id, body)
      setJob(next)
      setRevealedJob(null)
      void refreshHistory()
    } catch (error) {
      setStatus(errorText(error, 'Request failed'))
    } finally {
      setBusy(false)
    }
  }

  const setReveal = async (reveal: boolean) => {
    if (!job) return
    if (!reveal) {
      setRevealedJob(null)
      return
    }
    try {
      setRevealedJob(await getJob(job.id, true))
    } catch (error) {
      setStatus(errorText(error, 'Could not reveal'))
    }
  }

  const openJob = async (id: string) => {
    try {
      setRevealedJob(null)
      setJob(await getJob(id))
      window.setTimeout(() => progressRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
    } catch (error) {
      setStatus(errorText(error, 'Could not open the job'))
    }
  }

  const canFetch = form.host.trim() !== '' && !busy
  const canStart =
    Boolean(hostKey) && confirmed && form.ssh_user.trim() !== '' && form.ups_name.trim() !== '' && !busy && !jobRunning
  const shown = revealedJob ?? job
  const blocked = Boolean(hostKey?.known && hostKey.matches_known === false)

  return (
    <div className="provision">
      <div className="options_card">
        <div className="card_header">
          <h2>Provision a NUT server</h2>
          <p className="card_subtitle">
            Turn a Raspberry Pi (Raspberry Pi OS Lite / Debian) with a USB UPS into a NUT server: Nutify installs NUT,
            detects the UPS, writes tested configs (pollinterval, MAXAGE, udev rule, stale-data watchdog), verifies it,
            and adds it as a target.
          </p>
        </div>

        <section className="provision-block">
          <h3>
            <span className="provision-num">1</span> Nutify's SSH key
          </h3>
          {keyError ? <p className="provision-error">{keyError}</p> : null}
          {sshKey ? (
            <>
              <p className="provision-note">
                Run this once on the Pi as the user Nutify will log in as (or enter the SSH password below and Nutify
                installs the key itself on the first connection):
              </p>
              <pre className="provision-code provision-code--wrap">{sshKey.authorized_keys_command}</pre>
              <div className="provision-row">
                <CopyButton text={sshKey.authorized_keys_command} label="Copy command" />
                <CopyButton text={sshKey.public_key} label="Copy public key" />
                <span className="provision-note">
                  Key fingerprint <code>{sshKey.fingerprint}</code>
                </span>
              </div>
            </>
          ) : !keyError ? (
            <p className="provision-note">Loading…</p>
          ) : null}
        </section>

        <section className="provision-block">
          <h3>
            <span className="provision-num">2</span> Target Pi
          </h3>
          <div className="provision-form">
            <label>
              <span>Host or IP</span>
              <input className="options_input" value={form.host} placeholder="gr-ups-nut.local"
                onChange={(e) => update('host', e.target.value)} />
            </label>
            <label>
              <span>SSH port</span>
              <input className="options_input" type="number" min={1} max={65535} value={form.port}
                onChange={(e) => update('port', e.target.value)} />
            </label>
            <label>
              <span>SSH user</span>
              <input className="options_input" value={form.ssh_user} placeholder="pi" autoComplete="off"
                onChange={(e) => update('ssh_user', e.target.value)} />
            </label>
            <label>
              <span>UPS name</span>
              <input className="options_input" value={form.ups_name} placeholder="GameRoom" maxLength={32}
                onChange={(e) => update('ups_name', e.target.value)} />
            </label>
            <label className="provision-form__wide">
              <span>Description (optional)</span>
              <input className="options_input" value={form.description} placeholder="Game room APC" maxLength={64}
                onChange={(e) => update('description', e.target.value)} />
            </label>
            <label>
              <span>SSH password (first time only, optional)</span>
              <input className="options_input" type="password" autoComplete="off" value={form.ssh_password}
                onChange={(e) => update('ssh_password', e.target.value)} />
            </label>
            <label>
              <span>sudo password (only if sudo asks)</span>
              <input className="options_input" type="password" autoComplete="off" value={form.sudo_password}
                onChange={(e) => update('sudo_password', e.target.value)} />
            </label>
          </div>
          <p className="provision-note">Passwords are used for this run only. They are never stored or logged.</p>

          <button type="button" className="options_btn options_btn_secondary provision-link" aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}>
            <i className={`fas ${showAdvanced ? 'fa-chevron-up' : 'fa-chevron-down'}`} aria-hidden="true" /> Advanced
          </button>
          {showAdvanced ? (
            <div className="provision-form">
              <label>
                <span>Vendor ID (skip detection)</span>
                <input className="options_input" value={form.vendorid} placeholder="051d" maxLength={6}
                  onChange={(e) => update('vendorid', e.target.value)} />
              </label>
              <label>
                <span>Product ID</span>
                <input className="options_input" value={form.productid} placeholder="0002" maxLength={6}
                  onChange={(e) => update('productid', e.target.value)} />
              </label>
              <label>
                <span>NUT port</span>
                <input className="options_input" type="number" min={1} max={65535} value={form.nut_port}
                  onChange={(e) => update('nut_port', e.target.value)} />
              </label>
              <label>
                <span>Target name in Nutify</span>
                <input className="options_input" value={form.target_name} placeholder="GameRoom@gr-ups-nut"
                  onChange={(e) => update('target_name', e.target.value)} />
              </label>
              <label className="provision-check">
                <input type="checkbox" checked={form.install_watchdog}
                  onChange={(e) => update('install_watchdog', e.target.checked)} />
                <span>Install the stale-data watchdog (cron, every minute)</span>
              </label>
              <label className="provision-check">
                <input type="checkbox" checked={form.install_udev_rule}
                  onChange={(e) => update('install_udev_rule', e.target.checked)} />
                <span>Install the udev rule (USB reconnects)</span>
              </label>
              <label className="provision-check">
                <input type="checkbox" checked={form.register_target}
                  onChange={(e) => update('register_target', e.target.checked)} />
                <span>Add the UPS to Nutify when done</span>
              </label>
            </div>
          ) : null}

          <div className="provision-row">
            <button type="button" className="options_btn options_btn_secondary" disabled={!canFetch} onClick={() => void fetchFingerprint()}>
              <i className="fas fa-fingerprint" aria-hidden="true" /> Fetch host key
            </button>
          </div>
          {hostKeyError ? <p className="provision-error">{hostKeyError}</p> : null}
          {hostKey ? (
            <div className={`provision-hostkey${blocked ? ' is-blocked' : ''}`}>
              <div>
                <span className="provision-note">{hostKey.key_type}</span>
                <code className="provision-fingerprint">{hostKey.fingerprint}</code>
              </div>
              {hostKey.known && hostKey.matches_known ? (
                <p className="provision-ok">
                  <i className="fas fa-check" aria-hidden="true" /> Already trusted by Nutify.
                </p>
              ) : (
                <p className="provision-note">
                  Compare with <code>ssh-keygen -lf /etc/ssh/ssh_host_{hostKey.key_type.replace('ssh-', '').replace('ecdsa-sha2-nistp256', 'ecdsa')}_key.pub</code> on the Pi.
                </p>
              )}
              <label className="provision-check">
                <input type="checkbox" checked={confirmed} disabled={blocked} onChange={(e) => setConfirmed(e.target.checked)} />
                <span>I confirm this is the fingerprint of {form.host.trim()}</span>
              </label>
            </div>
          ) : null}
          <div className="provision-row">
            <button type="button" className="options_btn options_btn_primary" disabled={!canStart} onClick={() => void start()}>
              <i className="fas fa-rocket" aria-hidden="true" /> Start provisioning
            </button>
          </div>
          {status ? <p className="provision-error" role="alert">{status}</p> : null}
        </section>
      </div>

      {shown ? (
        <div className="options_card" ref={progressRef}>
          <div className="card_header">
            <h2>
              <span className="provision-num">3</span> {shown.options.ups_name} on {shown.ssh_user}@{shown.host}
            </h2>
            <p className="card_subtitle">
              Status: <strong>{shown.status}</strong>
              {shown.waiting_for === 'ups_pick' ? ' — pick a UPS' : ''}
              {shown.waiting_for === 'apply_confirm' ? ' — review and apply' : ''}
              {shown.facts && typeof shown.facts.os === 'string' ? ` · ${shown.facts.os}` : ''}
            </p>
          </div>
          {shown.error ? <p className="provision-error">{shown.error}</p> : null}
          <StepList steps={shown.steps} />
          <LogView entries={shown.log} open={logOpen} onToggle={() => setLogOpen((v) => !v)} />

          {shown.status === 'waiting' && shown.waiting_for === 'ups_pick' ? (
            <section className="provision-block">
              <h3>
                <span className="provision-num">4</span> Pick the UPS
              </h3>
              <UpsPicker candidates={shown.candidates} busy={busy}
                onPick={(index) => void sendContinue({ action: 'select_ups', index })} />
            </section>
          ) : null}

          {shown.status === 'waiting' && shown.waiting_for === 'apply_confirm' && shown.preview ? (
            <section className="provision-block">
              <h3>
                <span className="provision-num">5</span> Review the configuration
              </h3>
              <PreviewPanel
                key={`${shown.id}-${JSON.stringify(job?.options)}`}
                job={job ?? shown}
                files={shown.preview.files}
                revealed={Boolean(revealedJob)}
                busy={busy}
                onReveal={(reveal) => void setReveal(reveal)}
                onUpdate={(options) => void sendContinue({ action: 'update_options', options })}
                onApply={(sudoPassword) =>
                  void sendContinue({ action: 'apply', ...(sudoPassword ? { sudo_password: sudoPassword } : {}) })
                }
                onCancel={() => void sendContinue({ action: 'cancel' })}
              />
            </section>
          ) : null}

          {shown.status === 'succeeded' ? (
            <section className="provision-block">
              <h3>
                <span className="provision-num">6</span> Result
              </h3>
              <ResultPanel job={shown} credentials={shown.result.credentials} revealed={Boolean(revealedJob)}
                onReveal={(reveal) => void setReveal(reveal)} />
            </section>
          ) : null}

          {shown.status === 'running' ? (
            <div className="provision-row">
              <button type="button" className="options_btn options_btn_secondary" disabled={busy}
                onClick={() => void sendContinue({ action: 'cancel' })}>
                <i className="fas fa-stop" aria-hidden="true" /> Cancel after the current step
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="options_card">
        <div className="card_header">
          <h2>History</h2>
          <p className="card_subtitle">Past provisioning runs on this Nutify instance.</p>
        </div>
        <JobHistory jobs={history} onOpen={(id) => void openJob(id)} />
      </div>
    </div>
  )
}
