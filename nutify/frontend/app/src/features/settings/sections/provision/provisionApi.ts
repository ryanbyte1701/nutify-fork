/**
 * Provision API.
 *
 * Typed client for /api/provision (admin-only): Nutify's SSH key, host key
 * fingerprint lookup, and provisioning jobs.
 */

import { requestSettingsJson } from '../../../../lib/api/settingsShared'

export type SshKeyInfo = {
  public_key: string
  fingerprint: string
  authorized_keys_command: string
}

export type HostKeyInfo = {
  host: string
  port: number
  key_type: string
  fingerprint: string
  known: boolean
  matches_known: boolean | null
  known_fingerprints: string[]
}

export type StepStatus = 'pending' | 'running' | 'waiting' | 'done' | 'skipped' | 'warning' | 'failed'

export type ProvisionStep = {
  id: string
  label: string
  status: StepStatus
  message: string
}

export type ProvisionLogEntry = {
  ts: string
  level: 'info' | 'warning' | 'error' | 'command' | 'output'
  step: string | null
  message: string
}

export type UpsCandidate = {
  driver: string
  vendorid: string
  productid: string
  serial: string
  product: string
  vendor: string
  bus: string
  source: string
}

export type ProvisionOptions = {
  ups_name: string
  description: string
  driver: string
  vendorid: string
  productid: string
  serial: string
  pollinterval: number
  maxage: number
  listen_address: string
  nut_port: number
  install_watchdog: boolean
  install_udev_rule: boolean
  register_target: boolean
  target_name: string
  apc_ignorelb: boolean | null
  apc_charge_low: number
  apc_runtime_low: number
}

export type PreviewFile = {
  path: string
  content: string
  owner: string
  group: string
  mode: string
}

export type ProvisionCredentials = {
  admin_username: string
  admin_password: string
  monitor_username: string
  monitor_password: string
  recovery_username: string
  recovery_password: string
}

export type ProvisionResult = {
  backup_dir?: string
  remote_status?: string
  local_ok?: boolean
  local_output?: string
  target?: { id: number; name: string; ups_name: string; host: string; port: number }
  target_details?: { name: string; ups_name: string; host: string; port: number }
  register_hint?: string
  credentials?: ProvisionCredentials
}

export type ProvisionJob = {
  id: string
  created_at: string
  updated_at: string
  host: string
  port: number
  ssh_user: string
  status: 'running' | 'waiting' | 'succeeded' | 'failed' | 'cancelled'
  waiting_for: 'ups_pick' | 'apply_confirm' | null
  current_step: string | null
  error: string | null
  steps: ProvisionStep[]
  log: ProvisionLogEntry[]
  options: ProvisionOptions
  facts: Record<string, unknown>
  candidates: UpsCandidate[]
  preview: { files: PreviewFile[]; revealed: boolean } | null
  result: ProvisionResult
  needs_sudo_password: boolean
  apc_quirk_default: boolean
}

export type ProvisionJobSummary = {
  id: string
  created_at: string
  updated_at: string
  host: string
  port: number
  ssh_user: string
  status: ProvisionJob['status']
  waiting_for: ProvisionJob['waiting_for']
  ups_name: string | null
  error: string | null
}

export type StartJobPayload = {
  host: string
  port: number
  ssh_user: string
  confirmed_fingerprint: string
  sudo_password?: string
  ssh_password?: string
  options: Partial<ProvisionOptions>
}

export type ContinuePayload =
  | { action: 'select_ups'; index: number; sudo_password?: string }
  | { action: 'update_options'; options: Partial<ProvisionOptions> }
  | { action: 'apply'; sudo_password?: string }
  | { action: 'cancel' }

const BASE = '/api/provision'

export async function getSshKey(): Promise<SshKeyInfo> {
  const payload = await requestSettingsJson(`${BASE}/ssh-key`)
  return payload.data as SshKeyInfo
}

export async function getHostKey(host: string, port: number): Promise<HostKeyInfo> {
  const payload = await requestSettingsJson(`${BASE}/hostkey`, {
    method: 'POST',
    body: JSON.stringify({ host, port }),
  })
  return payload.data as HostKeyInfo
}

export async function startJob(body: StartJobPayload): Promise<ProvisionJob> {
  const payload = await requestSettingsJson(`${BASE}/jobs`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return payload.data as ProvisionJob
}

export async function getJob(id: string, reveal = false): Promise<ProvisionJob> {
  const payload = await requestSettingsJson(`${BASE}/jobs/${encodeURIComponent(id)}${reveal ? '?reveal=1' : ''}`)
  return payload.data as ProvisionJob
}

export async function continueJob(id: string, body: ContinuePayload): Promise<ProvisionJob> {
  const payload = await requestSettingsJson(`${BASE}/jobs/${encodeURIComponent(id)}/continue`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return payload.data as ProvisionJob
}

export async function listJobs(): Promise<ProvisionJobSummary[]> {
  const payload = await requestSettingsJson(`${BASE}/jobs`)
  return Array.isArray(payload.data) ? (payload.data as ProvisionJobSummary[]) : []
}

/** Copy text, falling back to a hidden textarea on plain-HTTP origins. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // fall through to the legacy path
  }
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(area)
  return ok
}
