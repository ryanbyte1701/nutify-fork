"""Native browser notifications (Web Push, RFC 8030/8291/8292).

Ported from upstream Nutify 0.4.0 (#213). Storage uses plain tables and the
fork's Fernet key instead of upstream's feature store.
"""

from .sender import send_event_notification, send_test_notification

__all__ = ['send_event_notification', 'send_test_notification']
