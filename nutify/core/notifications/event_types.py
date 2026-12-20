"""Canonical list of notification event types shared by all channels (#217).

Every channel (mail, ntfy, Telegram, webhook) stores its per-event routing in
the same ``ups_opt_notification`` rows, so they must agree on the event names.
FSD is emitted by upsmon separately but is folded into SHUTDOWN (see
``normalize_event_code``), so existing SHUTDOWN routing keeps covering it.
"""

from __future__ import annotations

# Original upsmon events, in the order the UI has always shown them.
CORE_EVENT_TYPES = (
    'ONLINE',
    'ONBATT',
    'LOWBATT',
    'COMMOK',
    'COMMBAD',
    'SHUTDOWN',
    'REPLBATT',
    'NOCOMM',
    'NOPARENT',
)

# Extra upsmon state notifications (NUT 2.8.0+: CAL/OFF/BYPASS, 2.8.2+: OVER/ALARM).
EXTENDED_EVENT_TYPES = (
    'OFF',
    'NOTOFF',
    'OVER',
    'NOTOVER',
    'ALARM',
    'NOTALARM',
    'BYPASS',
    'NOTBYPASS',
    'CAL',
    'NOTCAL',
)

NOTIFICATION_EVENT_TYPES = CORE_EVENT_TYPES + EXTENDED_EVENT_TYPES

# Aliases mapped onto canonical event codes.
EVENT_ALIASES = {
    'FSD': 'SHUTDOWN',
    'OVERLOAD': 'OVER',
    'NOTOVERLOAD': 'NOTOVER',
}
