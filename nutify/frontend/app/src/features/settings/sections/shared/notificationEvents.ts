/**
 * Notificationevents.
 *
 * Frontend module used by Nutify React UI flows and state management.
 */

export type NotificationEventMeta = {
  eventType: string
  inputIdSuffix: string
  iconClass: string
  title: string
  description: string
}

export const LEGACY_NOTIFICATION_EVENTS: NotificationEventMeta[] = [
  {
    eventType: 'ONLINE',
    inputIdSuffix: 'online',
    iconClass: 'fa-plug',
    title: 'UPS on Line Power',
    description: 'Notify when UPS returns to line power',
  },
  {
    eventType: 'ONBATT',
    inputIdSuffix: 'onbatt',
    iconClass: 'fa-battery-half',
    title: 'UPS on Battery',
    description: 'Notify when UPS switches to battery power',
  },
  {
    eventType: 'LOWBATT',
    inputIdSuffix: 'lowbatt',
    iconClass: 'fa-battery-empty',
    title: 'Low Battery',
    description: 'Notify when battery is running low',
  },
  {
    eventType: 'COMMOK',
    inputIdSuffix: 'commok',
    iconClass: 'fa-wifi',
    title: 'Communication Restored',
    description: 'Notify when UPS communication is restored',
  },
  {
    eventType: 'COMMBAD',
    inputIdSuffix: 'commbad',
    iconClass: 'fa-times-circle',
    title: 'Communication Lost',
    description: 'Notify when UPS communication is lost',
  },
  {
    eventType: 'SHUTDOWN',
    inputIdSuffix: 'shutdown',
    iconClass: 'fa-power-off',
    title: 'Shutdown Imminent',
    description: 'Notify when system shutdown is about to start (includes FSD)',
  },
  {
    eventType: 'REPLBATT',
    inputIdSuffix: 'replbatt',
    iconClass: 'fa-battery-full',
    title: 'Replace Battery',
    description: 'Notify when battery needs replacement',
  },
  {
    eventType: 'NOCOMM',
    inputIdSuffix: 'nocomm',
    iconClass: 'fa-wifi-slash',
    title: 'No Communication',
    description: 'Notify when UPS is not reachable',
  },
  {
    eventType: 'NOPARENT',
    inputIdSuffix: 'noparent',
    iconClass: 'fa-child',
    title: 'Parent Process Lost',
    description: 'Notify when parent process is lost',
  },
  // #217: extra upsmon states (NUT 2.8.0+: OFF/BYPASS/CAL, NUT 2.8.2+: OVER/ALARM).
  // FSD is folded into SHUTDOWN, so "Shutdown Imminent" also covers forced shutdowns.
  {
    eventType: 'OFF',
    inputIdSuffix: 'off',
    iconClass: 'fa-power-off',
    title: 'UPS Output Off',
    description: 'UPS output is off (after OFFDURATION upsmon may force a shutdown)',
  },
  {
    eventType: 'NOTOFF',
    inputIdSuffix: 'notoff',
    iconClass: 'fa-toggle-on',
    title: 'UPS Output On',
    description: 'UPS output is no longer off',
  },
  {
    eventType: 'OVER',
    inputIdSuffix: 'over',
    iconClass: 'fa-weight-hanging',
    title: 'UPS Overloaded',
    description: 'Notify when the UPS reports an overload',
  },
  {
    eventType: 'NOTOVER',
    inputIdSuffix: 'notover',
    iconClass: 'fa-check',
    title: 'Overload Cleared',
    description: 'UPS is no longer overloaded',
  },
  {
    eventType: 'ALARM',
    inputIdSuffix: 'alarm',
    iconClass: 'fa-bell',
    title: 'UPS Alarm',
    description: 'UPS reports one or more active alarms (ups.alarm)',
  },
  {
    eventType: 'NOTALARM',
    inputIdSuffix: 'notalarm',
    iconClass: 'fa-bell-slash',
    title: 'Alarm Cleared',
    description: 'UPS no longer reports active alarms',
  },
  {
    eventType: 'BYPASS',
    inputIdSuffix: 'bypass',
    iconClass: 'fa-random',
    title: 'UPS on Bypass',
    description: 'Load is powered through bypass and not protected',
  },
  {
    eventType: 'NOTBYPASS',
    inputIdSuffix: 'notbypass',
    iconClass: 'fa-shield-alt',
    title: 'Bypass Ended',
    description: 'UPS is no longer on bypass',
  },
  {
    eventType: 'CAL',
    inputIdSuffix: 'cal',
    iconClass: 'fa-sliders-h',
    title: 'Calibration Started',
    description: 'UPS runtime calibration in progress',
  },
  {
    eventType: 'NOTCAL',
    inputIdSuffix: 'notcal',
    iconClass: 'fa-flag-checkered',
    title: 'Calibration Finished',
    description: 'UPS runtime calibration finished',
  },
]
