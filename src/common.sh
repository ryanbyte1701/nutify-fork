#!/bin/bash

# Common variables and settings for all modules
# This file should be sourced by all other scripts

# ENABLE_LOG_STARTUP is preserved from the calling environment
# If not set, default to "N"
if [ "$ENABLE_LOG_STARTUP" != "Y" ]; then
    # Force to N regardless of previous value
    ENABLE_LOG_STARTUP="N"
fi
export ENABLE_LOG_STARTUP

# SSL_ENABLED is preserved from the calling environment
# If not set, default to "false"
if [ "$SSL_ENABLED" != "true" ]; then
    # Force to false regardless of previous value
    SSL_ENABLED="false"
fi
export SSL_ENABLED

# Set defaults for logging variables if not defined
# This ensures we never have empty values in the settings.txt file
if [ -z "${LOG}" ]; then
    LOG="false"
fi

if [ -z "${LOG_LEVEL}" ]; then
    LOG_LEVEL="INFO"
fi

if [ -z "${LOG_WERKZEUG}" ]; then
    LOG_WERKZEUG="false"
fi

# Common file paths
SETTINGS_FILE="/app/nutify/config/settings.txt"
APP_DIR="/app/nutify"
PID_FILE="/tmp/nutify_running.pid"
APP_PID_FILE="/tmp/nutify_app.pid"
NUT_LOG_DIR="/var/log/nut"
NUT_CONFIG_DIR="/etc/nut"
NUT_RUN_DIR="/var/run/nut"

# Define script directory as a fixed location in the container
SCRIPT_DIR="/usr/local/bin"

# ---------------------------------------------------------------------------
# Symlink-safe ownership/mode helpers.
#
# Startup runs as root, but several paths live in directories the unprivileged
# runtime user (nut) can write: /app/nutify (after PUID/PGID remap),
# instance/, logs/, /app/ssl. A plain `chown nut:nut path` or `chmod` follows a
# symlink that nut planted there (e.g. instance/nutify.db.sqlite -> /etc/shadow)
# and would hand the target to nut. These helpers never follow symlinks, skip
# them entirely, stay on one filesystem when recursing, and are best-effort:
# they always return 0 so they can never abort startup under `set -e`.
# ---------------------------------------------------------------------------

# own_nofollow SPEC PATH... : chown -h each existing, non-symlink path.
own_nofollow() {
    local spec="$1" path
    shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            echo "⚠️  Not changing ownership of symlink $path" >&2
            continue
        fi
        [ -e "$path" ] || continue
        chown -h "$spec" "$path" 2>/dev/null || true
    done
    return 0
}

# mode_nofollow MODE PATH... : chmod each existing, non-symlink path.
mode_nofollow() {
    local mode="$1" path
    shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            echo "⚠️  Not changing mode of symlink $path" >&2
            continue
        fi
        [ -e "$path" ] || continue
        chmod "$mode" "$path" 2>/dev/null || true
    done
    return 0
}

# own_tree_nofollow SPEC DIR... : recursive chown that never follows or
# changes symlinks and does not cross into other mounts.
own_tree_nofollow() {
    local spec="$1" path
    shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            echo "⚠️  Not changing ownership of symlink $path" >&2
            continue
        fi
        [ -e "$path" ] || continue
        find "$path" -xdev ! -type l -exec chown -h "$spec" {} + 2>/dev/null || true
    done
    return 0
}

# mode_tree_nofollow MODE DIR... : recursive chmod that skips symlinks.
mode_tree_nofollow() {
    local mode="$1" path
    shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            echo "⚠️  Not changing mode of symlink $path" >&2
            continue
        fi
        [ -e "$path" ] || continue
        find "$path" -xdev ! -type l -exec chmod "$mode" {} + 2>/dev/null || true
    done
    return 0
}

# Source log.sh if it exists to ensure logging is available
# Check if log.sh is in the same directory as this script
if [ -f "$SCRIPT_DIR/log.sh" ]; then
    . "$SCRIPT_DIR/log.sh"
fi 