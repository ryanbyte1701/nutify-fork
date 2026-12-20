/**
 * Appsidebar.
 *
 * Frontend module used by Nutify React UI flows and state management.
 */

import { NavLink, useLocation } from 'react-router-dom'

import { navForProfile } from '../app/router/nav'
import { useAppStore } from '../store/appStore'

export function AppSidebar() {
  const location = useLocation()
  const profile = useAppStore((state) => state.bootstrap?.monitoring.monitoring_profile ?? 'single')
  const isSettingsRoute =
    location.pathname.startsWith('/settings') || location.pathname.startsWith('/options')

  return (
    <aside className="sidebar">
      <div className="sidebar-logo" aria-label="Nutify">
        <span className="sidebar-mark">N</span>
      </div>
      <nav className="sidebar-nav">
        {navForProfile(profile).map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            className={({ isActive }) => {
              const active =
                item.path === '/settings'
                  ? isSettingsRoute
                  : isActive
              return ['nav-item', active ? 'active' : ''].join(' ')
            }}
            title={item.label}
          >
            <i className={`fas ${item.icon}`} aria-hidden="true" />
            <span className="nav-label">{item.label}</span>
          </NavLink>
        ))}
      </nav>
    </aside>
  )
}
