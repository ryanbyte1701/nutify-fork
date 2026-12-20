"""Length limits and config-file safety for user supplied names/descriptions (#188).

Descriptions end up inside quoted values in ups.conf (``desc = "..."``) and
target names are used as the fallback description, so they must never carry
newlines (config injection), backslashes (would escape the closing quote) or
double quotes. Limits are enforced here rather than by the SQLite column size
(SQLite does not enforce VARCHAR lengths, and changing a model column length
would make the startup integrity check rebuild the table).
"""

from __future__ import annotations

import re
from typing import Optional

MAX_DESCRIPTION_LENGTH = 255
MAX_TARGET_NAME_LENGTH = 255

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SPACES_RE = re.compile(r"\s+")


def sanitize_conf_description(value, fallback: str = '', max_length: int = MAX_DESCRIPTION_LENGTH) -> str:
    """Return a description that is safe inside a double-quoted NUT config value."""
    text = str(value if value is not None else '')
    text = _CONTROL_RE.sub(' ', text)
    text = text.replace('\\', '/').replace('"', "'")
    text = _SPACES_RE.sub(' ', text).strip()
    if not text:
        text = _SPACES_RE.sub(' ', _CONTROL_RE.sub(' ', str(fallback or ''))).strip()
        text = text.replace('\\', '/').replace('"', "'")
    return text[:max_length].rstrip()


def validate_display_text(value, field: str, max_length: int = MAX_TARGET_NAME_LENGTH,
                          forbid_quotes: bool = False) -> Optional[str]:
    """Return an error message for an invalid name/description, or None when valid."""
    text = str(value if value is not None else '')
    if _CONTROL_RE.search(text):
        return f"{field} cannot contain line breaks or control characters"
    if forbid_quotes and ('"' in text or '\\' in text):
        return f"{field} cannot contain double quotes or backslashes"
    if len(text.strip()) > max_length:
        return f"{field} must be at most {max_length} characters"
    return None
