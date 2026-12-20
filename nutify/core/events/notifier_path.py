"""Events Module.

Implements core runtime logic and helpers used by this feature.
"""

import os
import re
from pathlib import Path


def _ensure_executable(path: Path) -> None:
    """Best-effort: ensure notifier script can be executed directly by upsmon."""
    try:
        current_mode = path.stat().st_mode
        path.chmod(current_mode | 0o111)
    except Exception:
        pass


def _ensure_tmp_symlink(target: Path) -> Path:
    """
    Return a stable symlink path without spaces for NOTIFYCMD.

    Some development paths contain spaces (for example macOS workspaces).
    A fixed symlink in /tmp avoids command parsing issues in upsmon.
    """
    # Use a stable short path instead of platform-specific random temp folders.
    link_path = Path("/tmp/nutify_ups_notifier.py")
    try:
        if link_path.exists() or link_path.is_symlink():
            try:
                if link_path.is_symlink() and link_path.resolve() == target.resolve():
                    return link_path
            except Exception:
                pass
            link_path.unlink()
        link_path.symlink_to(target)
    except Exception:
        return target
    return link_path


def get_ups_notifier_command_path():
    """Return the absolute command path used by upsmon NOTIFYCMD."""
    override = str(os.environ.get("NUTIFY_NOTIFYCMD") or "").strip()
    if override:
        return override

    notifier_path = Path(__file__).resolve().parent / "ups_notifier.py"
    _ensure_executable(notifier_path)

    if " " in str(notifier_path):
        notifier_path = _ensure_tmp_symlink(notifier_path)

    return str(notifier_path)


_NOTIFYCMD_LINE_RE = re.compile(r"^[ \t]*NOTIFYCMD\b.*$", re.IGNORECASE | re.MULTILINE)
_SHUTDOWNCMD_LINE_RE = re.compile(r"^[ \t]*SHUTDOWNCMD\b.*$", re.IGNORECASE | re.MULTILINE)


def apply_notifycmd_line(content, command_path=None):
    """Return upsmon.conf content with exactly one NOTIFYCMD for Nutify.

    The first active NOTIFYCMD line is rewritten to the current notifier path
    and any further active NOTIFYCMD lines are dropped, so an old path left by
    a previous release, template or manual edit can never win. The command is
    inserted as a literal (no regex escape processing of the path).
    """
    notifycmd_line = f"NOTIFYCMD {command_path or get_ups_notifier_command_path()}"
    safe_content = str(content or "")

    if not safe_content.strip():
        return notifycmd_line + "\n"

    if _NOTIFYCMD_LINE_RE.search(safe_content):
        lines = []
        written = False
        for line in safe_content.split("\n"):
            if _NOTIFYCMD_LINE_RE.fullmatch(line):
                if written:
                    continue
                line = notifycmd_line
                written = True
            lines.append(line)
        return "\n".join(lines)

    match = _SHUTDOWNCMD_LINE_RE.search(safe_content)
    if match:
        end = match.end()
        return safe_content[:end] + "\n" + notifycmd_line + safe_content[end:]

    suffix = "" if safe_content.endswith("\n") else "\n"
    return safe_content + suffix + notifycmd_line + "\n"


# NOTIFYFLAG types Nutify forwards to its notifier (#217). upsmon only knows
# the types its version implements; CAL/OFF/BYPASS arrived with NUT 2.8.0 and
# ALARM/OVER (with per-UPS alarm handling) with NUT 2.8.2. FSD is emitted by
# upsmon separately but Nutify folds it into SHUTDOWN for routing.
NOTIFYFLAG_BASE_TYPES = (
    "ONLINE", "ONBATT", "LOWBATT", "FSD", "COMMOK", "COMMBAD",
    "SHUTDOWN", "REPLBATT", "NOCOMM", "NOPARENT",
)
NOTIFYFLAG_NUT_280_TYPES = ("CAL", "NOTCAL", "OFF", "NOTOFF", "BYPASS", "NOTBYPASS")
NOTIFYFLAG_NUT_282_TYPES = ("OVER", "NOTOVER", "ALARM", "NOTALARM")
NOTIFYFLAG_DEFAULT_FLAGS = "SYSLOG+WALL+EXEC"

_NOTIFYFLAG_LINE_RE = re.compile(r"^[ \t]*NOTIFYFLAG[ \t]+(\S+)", re.IGNORECASE)
_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def parse_nut_version(text):
    """Return a (major, minor, patch) tuple from `upsmon -V` style output, or None."""
    match = _VERSION_RE.search(str(text or ""))
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


_detected_upsmon_version = None


def detect_upsmon_version():
    """Best-effort NUT version of the local upsmon (cached), or None when unknown."""
    global _detected_upsmon_version
    if _detected_upsmon_version is not None:
        return _detected_upsmon_version or None
    version = None
    try:
        import subprocess

        for binary in ("/usr/sbin/upsmon", "/sbin/upsmon", "upsmon"):
            try:
                result = subprocess.run([binary, "-V"], capture_output=True, text=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                continue
            version = parse_nut_version((result.stdout or "") + (result.stderr or ""))
            if version:
                break
    except Exception:
        version = None
    _detected_upsmon_version = version or ()
    return version


def supported_notifyflag_types(nut_version=None):
    """NOTIFYFLAG types that the given upsmon version accepts.

    With an unknown version only types every NUT 2.8 release accepts are
    returned, so an older native upsmon is never fed names it does not know.
    """
    types = list(NOTIFYFLAG_BASE_TYPES) + list(NOTIFYFLAG_NUT_280_TYPES)
    if nut_version and tuple(nut_version) >= (2, 8, 2):
        types.extend(NOTIFYFLAG_NUT_282_TYPES)
    return types


def apply_notifyflag_lines(content, notify_types=None):
    """Append `NOTIFYFLAG <TYPE> SYSLOG+WALL+EXEC` for types not configured yet.

    Existing NOTIFYFLAG lines (including user customisations such as IGNORE)
    are left untouched; commented lines do not count. New lines are inserted
    after the last active NOTIFYFLAG line, or at the end of the file.
    Running it twice never duplicates lines.
    """
    safe_content = str(content or "")
    wanted = list(notify_types) if notify_types is not None else supported_notifyflag_types(
        detect_upsmon_version()
    )
    lines = safe_content.split("\n")
    present = set()
    last_flag_index = None
    for index, line in enumerate(lines):
        match = _NOTIFYFLAG_LINE_RE.match(line)
        if match:
            present.add(match.group(1).upper())
            last_flag_index = index

    missing = [item for item in wanted if item.upper() not in present]
    if not missing:
        return safe_content

    new_lines = [f"NOTIFYFLAG {item.upper()} {NOTIFYFLAG_DEFAULT_FLAGS}" for item in missing]
    if last_flag_index is not None:
        lines[last_flag_index + 1:last_flag_index + 1] = new_lines
        return "\n".join(lines)

    if not safe_content.strip():
        return "\n".join(new_lines) + "\n"
    suffix = "" if safe_content.endswith("\n") else "\n"
    return safe_content + suffix + "\n".join(new_lines) + "\n"
