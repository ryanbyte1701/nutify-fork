/**
 * Settingspage.
 *
 * Unified settings page: every tab the current user may see, organised into
 * labelled groups (This UPS, Delivery, System, Access, About) with a sticky
 * grouped side nav on desktop and a compact grouped <select> on mobile.
 *
 * Per-UPS sections read the active target from `useAppStore().activeTargetId`
 * (the UPS picked in the top bar) and scope their API calls with it; the
 * legacy `?view=target|system` parameter never affected that scoping, so it is
 * still accepted (to pick a sensible default tab) but no longer hides tabs.
 */

import { useMemo, useState } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'

import { useAppStore } from '../../store/appStore'
import { PowerFlowSection } from './sections/PowerFlowSection'
import { ProviderSection } from './sections/ProviderSection'
import { NotifySection } from './sections/NotifySection'
import { ReporterSection } from './sections/ReporterSection'
import { DatabaseSection } from './sections/DatabaseSection'
import { LogsSection } from './sections/LogsSection'
import { AdvancedNutSection } from './sections/AdvancedNutSection'
import { RenamerSection } from './sections/RenamerSection'
import { OperationsSection } from './sections/OperationsSection'
import { AdminSection } from './sections/AdminSection'
import { AboutSection } from './sections/AboutSection'
import { AppSection } from './sections/AppSection'
import { ScriptActionsSection } from './sections/ScriptActionsSection'
import { AuthenticationSection } from './sections/AuthenticationSection'
import { ProvisionSection } from './sections/ProvisionSection'

type SettingsScope = 'target' | 'system'

type SettingsGroupId = 'target' | 'delivery' | 'system' | 'access' | 'about'

type SettingsGroup = {
  id: SettingsGroupId
  label: string
  /** Groups without a visible heading (About) render as a separated footer item. */
  showHeading: boolean
}

type SettingsTab = {
  id: string
  label: string
  icon: string
  group: SettingsGroupId
  scope: SettingsScope
  /** Section scopes its data to the UPS selected in the top bar. */
  targetAware: boolean
  /** Extra search terms, including the old tab names. */
  keywords: string
  legacyDataTab: string
  legacyContentId: string
}

const SETTINGS_GROUPS: SettingsGroup[] = [
  { id: 'target', label: 'This UPS', showHeading: true },
  { id: 'delivery', label: 'Delivery', showHeading: true },
  { id: 'system', label: 'System', showHeading: true },
  { id: 'access', label: 'Access', showHeading: true },
  { id: 'about', label: 'About', showHeading: false },
]

const SETTINGS_TABS: SettingsTab[] = [
  {
    id: 'notify',
    label: 'Notifications',
    icon: 'fa-bell',
    group: 'target',
    scope: 'target',
    targetAware: true,
    keywords: 'notify events alerts on battery online offline',
    legacyDataTab: 'Notify',
    legacyContentId: 'Notify_tab',
  },
  {
    id: 'reporter',
    label: 'Reports',
    icon: 'fa-file-alt',
    group: 'target',
    scope: 'target',
    targetAware: true,
    keywords: 'reporter report schedule email pdf',
    legacyDataTab: 'Reporter',
    legacyContentId: 'Reporter_tab',
  },
  {
    id: 'powerflow',
    label: 'Power & Energy',
    icon: 'fa-bolt',
    group: 'target',
    scope: 'target',
    targetAware: true,
    keywords: 'powerflow variables energy cost price currency nominal power realtime',
    legacyDataTab: 'variables',
    legacyContentId: 'variables_tab',
  },
  {
    id: 'scripts',
    label: 'Battery Scripts',
    icon: 'fa-terminal',
    group: 'target',
    scope: 'target',
    targetAware: true,
    keywords: 'scripts shell actions shutdown battery automation',
    legacyDataTab: 'Scripts',
    legacyContentId: 'Scripts_tab',
  },
  {
    id: 'provider',
    label: 'Notification Channels',
    icon: 'fa-paper-plane',
    group: 'delivery',
    scope: 'system',
    targetAware: false,
    keywords: 'provider mail email smtp ntfy telegram webhook',
    legacyDataTab: 'Provider',
    legacyContentId: 'Provider_tab',
  },
  {
    id: 'advanced',
    label: 'NUT & Clock',
    icon: 'fa-cogs',
    group: 'system',
    scope: 'system',
    targetAware: false,
    keywords: 'advanced nut upsd upsmon runtime diagnostics clock time format',
    legacyDataTab: 'Advanced',
    legacyContentId: 'Advanced_tab',
  },
  {
    id: 'renamer',
    label: 'Variable Mapping',
    icon: 'fa-exchange-alt',
    group: 'system',
    scope: 'system',
    targetAware: true,
    keywords: 'remapper renamer variables mapping vendor canonical',
    legacyDataTab: 'Renamer',
    legacyContentId: 'Renamer_tab',
  },
  {
    id: 'operations',
    label: 'Derived Values',
    icon: 'fa-calculator',
    group: 'system',
    scope: 'system',
    targetAware: true,
    keywords: 'operations formulas calculations derived metrics',
    legacyDataTab: 'Operations',
    legacyContentId: 'Operations_tab',
  },
  {
    id: 'database',
    label: 'Database',
    icon: 'fa-database',
    group: 'system',
    scope: 'system',
    targetAware: false,
    keywords: 'storage retention backup restore maintenance',
    legacyDataTab: 'Database',
    legacyContentId: 'Database_tab',
  },
  {
    id: 'log',
    label: 'Logs',
    icon: 'fa-stream',
    group: 'system',
    scope: 'system',
    targetAware: false,
    keywords: 'log diagnostics debug',
    legacyDataTab: 'Log',
    legacyContentId: 'Log_tab',
  },
  {
    id: 'provision',
    label: 'Provision NUT Server',
    icon: 'fa-server',
    group: 'system',
    scope: 'system',
    targetAware: false,
    keywords: 'provision raspberry pi zero nut server ssh install setup remote',
    legacyDataTab: 'Provision',
    legacyContentId: 'Provision_tab',
  },
  {
    id: 'authentication',
    label: 'Sign-in & SSO',
    icon: 'fa-fingerprint',
    group: 'access',
    scope: 'system',
    targetAware: false,
    keywords: 'authentication login oidc sso password',
    legacyDataTab: 'Authentication',
    legacyContentId: 'Authentication_tab',
  },
  {
    id: 'admin',
    label: 'Users & Roles',
    icon: 'fa-user-shield',
    group: 'access',
    scope: 'system',
    targetAware: false,
    keywords: 'admin users roles permissions accounts recovery',
    legacyDataTab: 'Admin',
    legacyContentId: 'Admin_tab',
  },
  {
    id: 'app',
    label: 'App & Language',
    icon: 'fa-mobile-alt',
    group: 'system',
    scope: 'system',
    targetAware: true,
    keywords: 'language translation chinese push notifications browser phone install pwa web app device',
    legacyDataTab: 'App',
    legacyContentId: 'App_tab',
  },
  {
    id: 'about',
    label: 'About',
    icon: 'fa-info-circle',
    group: 'about',
    scope: 'system',
    targetAware: false,
    keywords: 'version release license support',
    legacyDataTab: 'About',
    legacyContentId: 'About_tab',
  },
]

const TAB_ALIASES: Record<string, string> = {
  variables: 'powerflow',
  logs: 'log',
  workspace: 'advanced',
  email: 'provider',
  extranotifs: 'provider',
  telegram: 'provider',
  webhook: 'provider',
  notifications: 'notify',
  reporting: 'reporter',
  report: 'reporter',
  remapper: 'renamer',
  options: 'powerflow',
  auth: 'authentication',
  oidc: 'authentication',
  sso: 'authentication',
}

const TAB_PERMISSION_ALIASES: Record<string, string[]> = {
  provider: ['provider', 'email', 'extranotifs', 'telegram', 'webhook'],
  notify: ['notify', 'email', 'extranotifs', 'telegram', 'webhook'],
  reporter: ['reporter', 'report', 'email'],
}

const TAB_DESCRIPTIONS: Record<string, string> = {
  notify: 'Route UPS events through the configured delivery channels.',
  reporter: 'Control report generation, delivery, and scheduling for this target.',
  powerflow: 'Tune target display, electrical calculations, and realtime behavior.',
  provider: 'Configure mail, ntfy, Telegram, and webhook delivery providers.',
  advanced: 'Manage NUT runtime, target identity, diagnostics, and clock preferences.',
  authentication: 'Configure local sign-in and single sign-on (OIDC).',
  admin: 'Control users, roles, permissions, and account recovery.',
  database: 'Inspect storage health, retention, backup, and maintenance operations.',
  log: 'Review application, NUT, event, and delivery diagnostics.',
  renamer: 'Map vendor-specific NUT variables into Nutify canonical metrics.',
  operations: 'Build and validate derived values from available UPS telemetry.',
  scripts: 'Create guarded shell actions triggered by target battery conditions.',
  about: 'Review release, project, support, and license information.',
  provision: 'Set up a Raspberry Pi as a NUT server over SSH',
}

function normalizeTabId(value: string | null): string | null {
  if (!value) {
    return null
  }
  const normalized = value.trim().toLowerCase()
  if (!normalized) {
    return null
  }
  if (SETTINGS_TABS.some((tab) => tab.id === normalized)) {
    return normalized
  }
  if (TAB_ALIASES[normalized]) {
    return TAB_ALIASES[normalized]
  }
  return null
}

/**
 * Legacy scope hint (`?view=`, `/settings/system`, ...). Only used to choose the
 * default tab when no explicit tab is requested; it never filters tabs.
 */
function resolveScopeHint(pathname: string, queryView: string | null): SettingsScope | null {
  if (queryView === 'system' || queryView === 'target') {
    return queryView
  }
  if (pathname.startsWith('/settings/system') || pathname.startsWith('/options/system')) {
    return 'system'
  }
  return null
}

function resolveTabFromRoute(pathname: string, searchTab: string | null): string | null {
  const explicitTab = normalizeTabId(searchTab)
  if (explicitTab) {
    return explicitTab
  }
  if (pathname.startsWith('/options/database')) return 'database'
  if (pathname.startsWith('/options/logs') || pathname.startsWith('/options/log')) return 'log'
  if (pathname.startsWith('/options/renamer')) return 'renamer'
  if (pathname.startsWith('/options/operations')) return 'operations'
  if (pathname.startsWith('/options/authentication')) return 'authentication'
  if (pathname.startsWith('/options/scripts')) return 'scripts'
  if (pathname.startsWith('/settings/advanced')) return 'advanced'
  return null
}

function matchesQuery(tab: SettingsTab, query: string): boolean {
  if (!query) {
    return true
  }
  const group = SETTINGS_GROUPS.find((entry) => entry.id === tab.group)
  const haystack = [tab.label, TAB_DESCRIPTIONS[tab.id] ?? '', tab.keywords, group?.label ?? '']
    .join(' ')
    .toLowerCase()
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((term) => haystack.includes(term))
}

function renderTab(tabId: string) {
  switch (tabId) {
    case 'provider':
      return <ProviderSection />
    case 'notify':
      return <NotifySection />
    case 'reporter':
      return <ReporterSection />
    case 'database':
      return <DatabaseSection />
    case 'log':
      return <LogsSection />
    case 'advanced':
      return <AdvancedNutSection />
    case 'renamer':
      return <RenamerSection />
    case 'operations':
      return <OperationsSection />
    case 'admin':
      return <AdminSection />
    case 'authentication':
      return <AuthenticationSection />
    case 'about':
      return <AboutSection />
    case 'app':
      return <AppSection />
    case 'provision':
      return <ProvisionSection />
    case 'scripts':
      return <ScriptActionsSection />
    case 'powerflow':
    default:
      return <PowerFlowSection />
  }
}

export function SettingsPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const [filter, setFilter] = useState('')
  const bootstrap = useAppStore((state) => state.bootstrap)
  const targets = useAppStore((state) => state.targets)
  const activeTargetId = useAppStore((state) => state.activeTargetId)

  const isAdmin = Boolean(bootstrap?.settings?.is_admin)
  const optionsTabs = useMemo(
    () => bootstrap?.settings?.options_tabs ?? {},
    [bootstrap?.settings?.options_tabs],
  )
  const isMultiUps =
    bootstrap?.monitoring.monitoring_profile === 'multi' && targets.filter((t) => t.enabled !== false).length > 1

  const activeUpsName = useMemo(() => {
    const fromStore = targets.find((target) => target.id === activeTargetId)?.name
    if (fromStore) {
      return fromStore
    }
    const active = bootstrap?.monitoring.active_target
    const maybeName = active && typeof active === 'object' ? active['name'] : null
    return typeof maybeName === 'string' && maybeName.trim() ? maybeName : 'Primary UPS'
  }, [activeTargetId, bootstrap?.monitoring.active_target, targets])

  const visibleTabs = useMemo(
    () =>
      SETTINGS_TABS.filter((tab) => {
        if (tab.id === 'about' || tab.id === 'app') {
          return true
        }
        if (tab.id === 'authentication' || tab.id === 'provision') {
          return isAdmin
        }
        if (isAdmin) {
          return true
        }
        const permissionKeys = TAB_PERMISSION_ALIASES[tab.id] ?? [tab.id]
        return permissionKeys.some((key) => Boolean(optionsTabs[key]))
      }),
    [isAdmin, optionsTabs],
  )

  const activeTab = useMemo(() => {
    const fromRoute = resolveTabFromRoute(location.pathname, searchParams.get('tab'))
    if (fromRoute && visibleTabs.some((tab) => tab.id === fromRoute)) {
      return fromRoute
    }
    const scopeHint = resolveScopeHint(location.pathname, searchParams.get('view'))
    if (scopeHint) {
      const firstInScope = visibleTabs.find((tab) => tab.scope === scopeHint && tab.id !== 'about')
      if (firstInScope) {
        return firstInScope.id
      }
    }
    return visibleTabs[0]?.id ?? null
  }, [location.pathname, searchParams, visibleTabs])

  const filteredTabs = useMemo(
    () => visibleTabs.filter((tab) => matchesQuery(tab, filter.trim())),
    [filter, visibleTabs],
  )

  const groupedTabs = useMemo(
    () =>
      SETTINGS_GROUPS.map((group) => ({
        group,
        tabs: filteredTabs.filter((tab) => tab.group === group.id),
      })).filter((entry) => entry.tabs.length > 0),
    [filteredTabs],
  )

  const selectGroups = useMemo(
    () =>
      SETTINGS_GROUPS.map((group) => ({
        group,
        tabs: visibleTabs.filter((tab) => tab.group === group.id),
      })).filter((entry) => entry.tabs.length > 0),
    [visibleTabs],
  )

  const selectTab = (tabId: string) => {
    const params = new URLSearchParams()
    params.set('tab', tabId)
    navigate(`/settings?${params.toString()}`)
  }

  const activeTabDefinition = visibleTabs.find((tab) => tab.id === activeTab)

  if (!activeTab || !activeTabDefinition) {
    return (
      <section className="page">
        <article className="options_card">
          <p className="text-sm text-slate-400">No settings are available for your account.</p>
        </article>
      </section>
    )
  }

  const activeGroup = SETTINGS_GROUPS.find((group) => group.id === activeTabDefinition.group)

  return (
    <section className="page settings-layout" data-settings-view={activeTabDefinition.scope}>
      <nav className="settings-nav" aria-label="Settings sections">
        <div className="settings-nav__search">
          <i className="fas fa-search" aria-hidden="true" />
          <input
            type="search"
            value={filter}
            placeholder="Find a setting…"
            aria-label="Filter settings sections"
            onChange={(event) => setFilter(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setFilter('')
              } else if (event.key === 'Enter' && filteredTabs.length > 0) {
                selectTab(filteredTabs[0].id)
              }
            }}
          />
        </div>

        <div className="settings-nav__groups">
          {groupedTabs.length === 0 ? (
            <p className="settings-nav__empty">No sections match “{filter.trim()}”.</p>
          ) : null}
          {groupedTabs.map(({ group, tabs }) => (
            <div
              key={group.id}
              className={['settings-nav__group', group.showHeading ? '' : 'settings-nav__group--footer'].join(' ').trim()}
            >
              {group.showHeading ? (
                <div className="settings-nav__heading">
                  <span>{group.label}</span>
                  {group.id === 'target' ? (
                    <span
                      className="settings-nav__ups"
                      title={isMultiUps ? 'These settings apply to the UPS selected in the top bar' : undefined}
                    >
                      <i className="fas fa-car-battery" aria-hidden="true" />
                      {activeUpsName}
                    </span>
                  ) : null}
                </div>
              ) : null}
              {group.id === 'target' && isMultiUps ? (
                <p className="settings-nav__hint">Applies to the UPS selected in the top bar.</p>
              ) : null}
              <ul>
                {tabs.map((tab) => (
                  <li key={tab.id}>
                    <button
                      type="button"
                      className={['settings-nav__item', activeTab === tab.id ? 'active' : ''].join(' ').trim()}
                      aria-current={activeTab === tab.id ? 'page' : undefined}
                      data-tab={tab.legacyDataTab}
                      data-settings-scope={tab.scope}
                      onClick={() => selectTab(tab.id)}
                    >
                      <i className={`fas ${tab.icon}`} aria-hidden="true" />
                      <span>{tab.label}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </nav>

      <div className="settings-mobile-picker">
        <label htmlFor="settings-section-select">Settings section</label>
        <div className="settings-mobile-picker__control">
          <i className={`fas ${activeTabDefinition.icon}`} aria-hidden="true" />
          <select
            id="settings-section-select"
            value={activeTab}
            onChange={(event) => selectTab(event.target.value)}
          >
            {selectGroups.map(({ group, tabs }) => (
              <optgroup
                key={group.id}
                label={group.id === 'target' ? `${group.label} — ${activeUpsName}` : group.label}
              >
                {tabs.map((tab) => (
                  <option key={tab.id} value={tab.id}>
                    {tab.label}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          <i className="fas fa-chevron-down settings-mobile-picker__caret" aria-hidden="true" />
        </div>
      </div>

      <div className="settings-content">
        <header className="settings-content__header">
          <div className="settings-content__title">
            <span className="settings-content__group">{activeGroup?.label ?? 'Settings'}</span>
            <h1>{activeTabDefinition.label}</h1>
            <p>{TAB_DESCRIPTIONS[activeTabDefinition.id] ?? 'Configure Nutify behavior and runtime preferences.'}</p>
          </div>
          {activeTabDefinition.targetAware ? (
            <span
              className="settings-content__scope"
              title="This section is scoped to the UPS selected in the top bar"
            >
              <i className="fas fa-car-battery" aria-hidden="true" />
              {isMultiUps ? `Applies to ${activeUpsName}` : activeUpsName}
            </span>
          ) : null}
        </header>

        <div
          key={activeTabDefinition.id}
          id={activeTabDefinition.legacyContentId}
          className="options_tab_content active"
        >
          {renderTab(activeTabDefinition.id)}
        </div>
      </div>
    </section>
  )
}
