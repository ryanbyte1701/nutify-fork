/**
 * Nav.
 *
 * Frontend module used by Nutify React UI flows and state management.
 */

export type NavItem = {
  path: string
  label: string
  icon: string
  /** Only shown when several UPS are monitored (then Home is the fleet overview). */
  multiOnly?: boolean
}

export function navForProfile(profile: string): NavItem[] {
  const multi = profile === 'multi'
  return dashboardNav
    .filter((item) => multi || !item.multiOnly)
    .map((item) => (multi && item.path === '/' ? { ...item, label: 'Overview', icon: 'fa-th-large' } : item))
}

export const dashboardNav: NavItem[] = [
  { path: '/', label: 'Home', icon: 'fa-home' },
  { path: '/ups', label: 'UPS Dashboard', icon: 'fa-tachometer-alt', multiOnly: true },
  { path: '/energy', label: 'Energy', icon: 'fa-plug' },
  { path: '/power', label: 'Power', icon: 'fa-bolt' },
  { path: '/battery', label: 'Battery', icon: 'fa-battery-full' },
  { path: '/voltage', label: 'Voltage', icon: 'fa-chart-line' },
  { path: '/ups_info', label: 'Info', icon: 'fa-info-circle' },
  { path: '/upscmd', label: 'Command', icon: 'fa-terminal' },
  { path: '/upsrw', label: 'UPS Variables', icon: 'fa-edit' },
  { path: '/events', label: 'Events', icon: 'fa-bell' },
  { path: '/settings', label: 'Settings', icon: 'fa-sliders-h' },
]
