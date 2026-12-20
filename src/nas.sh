#!/bin/bash

# NAS compatibility helpers (Synology DSM, QNAP, Unraid, TrueNAS ...).
#
# Synology shared folders are usually btrfs with Windows-style ACLs. On those
# folders chmod/chown from inside a container can fail with "Operation not
# permitted", which used to abort the entrypoint (set -e) and put the
# container into a restart loop. These helpers make ownership changes
# best-effort and instead verify what actually matters: can the runtime user
# write the persistent directories?

SCRIPT_DIR="/usr/local/bin"
. "$SCRIPT_DIR/common.sh"

# Remap the runtime "nut" user/group to the IDs that own the host folders.
# PUID/PGID follow the convention used by most NAS container images.
apply_puid_pgid() {
    local want_uid="${PUID:-}"
    local want_gid="${PGID:-}"
    local user="nut"
    local before="$(id -u "$user"):$(id -g "$user")"

    if [ -n "$want_gid" ]; then
        if ! [[ "$want_gid" =~ ^[0-9]+$ ]] || [ "$want_gid" = "0" ]; then
            startup_log "WARNING: Ignoring invalid PGID='$want_gid' (must be a non-zero number)"
        elif [ "$(id -g "$user")" != "$want_gid" ]; then
            groupmod -o -g "$want_gid" "$user" 2>/dev/null \
                && startup_log "Runtime group '$user' remapped to GID $want_gid (PGID)" \
                || startup_log "WARNING: Could not remap group '$user' to GID $want_gid"
        fi
    fi

    if [ -n "$want_uid" ]; then
        if ! [[ "$want_uid" =~ ^[0-9]+$ ]] || [ "$want_uid" = "0" ]; then
            startup_log "WARNING: Ignoring invalid PUID='$want_uid' (must be a non-zero number)"
        elif [ "$(id -u "$user")" != "$want_uid" ]; then
            usermod -o -u "$want_uid" "$user" 2>/dev/null \
                && startup_log "Runtime user '$user' remapped to UID $want_uid (PUID)" \
                || startup_log "WARNING: Could not remap user '$user' to UID $want_uid"
        fi
    fi

    # Image-owned runtime paths follow the new IDs (bind mounts are handled
    # by the regular, best-effort permission steps).
    if [ "$(id -u "$user"):$(id -g "$user")" != "$before" ]; then
        # Symlink-safe: these trees are writable by the runtime user.
        own_tree_nofollow "$user:$user" /app/nutify/config /app/ssl /var/log/nut /var/run/nut /etc/mail
        own_nofollow "$user:$user" /app/nutify /app/nutify/core/events/ups_notifier.py
    fi
}

# chown/chmod that never aborts startup; logs once per path on failure.
# Symlinks are skipped (never followed): callers pass paths the runtime user
# may be able to replace.
safe_own() {
    local spec="$1" path; shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            startup_log "WARNING: not changing ownership of symlink $path"
            continue
        fi
        chown -h "$spec" "$path" 2>/dev/null || startup_log "NOTE: could not chown $path (ACL-managed or read-only share?)"
    done
    return 0
}

safe_mode() {
    local mode="$1" path; shift
    for path in "$@"; do
        if [ -L "$path" ]; then
            startup_log "WARNING: not changing mode of symlink $path"
            continue
        fi
        chmod "$mode" "$path" 2>/dev/null || startup_log "NOTE: could not chmod $path (ACL-managed or read-only share?)"
    done
    return 0
}

# Report (do not fail on) persistent paths the runtime user cannot write.
check_writable_paths() {
    local user="${NUTIFY_WEB_USER:-nut}"
    local problems=0
    local path probe

    for path in /app/nutify/instance /app/nutify/logs /etc/nut; do
        mkdir -p "$path" 2>/dev/null
        probe="$path/.nutify-write-test-$$"
        if gosu "$user" sh -c "touch '$probe' && rm -f '$probe'" 2>/dev/null; then
            continue
        fi
        problems=$((problems + 1))
        echo "⚠️  $path is not writable by '$user' (uid $(id -u "$user"), gid $(id -g "$user"))."
    done

    if [ "$problems" -gt 0 ]; then
        echo "   Fix one of these on the host, then restart the container:"
        echo "   - set PUID/PGID to the owner of your Nutify folder (Synology: run 'id' over SSH, often 1026/100), or"
        echo "   - give that user read/write on the folder (Synology: File Station > Properties > Permission)."
        startup_log "WARNING: $problems persistent path(s) not writable by $user"
    fi
    return 0
}

# Warn about the Synology combination that silently breaks USB monitoring:
# DSM's own UPS service grabs the USB UPS, so a second driver cannot.
synology_hints() {
    if [ -f /etc.defaults/VERSION ] || [ -n "${SYNOLOGY:-}" ] || grep -qi synology /proc/version 2>/dev/null; then
        startup_log "Synology host detected"
        echo "ℹ️  Synology tip: if DSM 'UPS support' is enabled with a USB UPS, DSM owns the device."
        echo "   Either use DSM as the NUT server (Nutify setup: Remote NUT, host = NAS IP, user monuser / secret, UPS 'ups'),"
        echo "   or disable UPS support in DSM so Nutify can drive the USB UPS."
    fi
}
