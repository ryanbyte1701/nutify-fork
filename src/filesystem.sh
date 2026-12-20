#!/bin/bash

# Filesystem utility functions
# This file contains all directory and permission management functions

# Source common variables
SCRIPT_DIR="/usr/local/bin"
. "$SCRIPT_DIR/common.sh"

# Function to ensure directories exist with proper permissions
create_dirs() {
    # Get settings directory path
    settings_dir="$(dirname "$SETTINGS_FILE")"
    
    for dir in "$settings_dir" "$NUT_CONFIG_DIR"; do
        if [ ! -d "$dir" ]; then
            startup_log "Creating directory: $dir"
            mkdir -p "$dir"
            if [ $? -ne 0 ]; then
                startup_log "ERROR: Failed to create directory $dir"
                return 1
            fi
        fi
    done
    
    # Set proper permissions for NUT directory (best-effort on NAS shares)
    chown -R nut:nut "$NUT_CONFIG_DIR" 2>/dev/null || true
    chmod 750 "$NUT_CONFIG_DIR" 2>/dev/null || true
    return 0
}

# Function to ensure proper PID directory permissions
ensure_pid_dirs() {
    # Create PID directories if they don't exist
    for dir in "$NUT_RUN_DIR" "/run"; do
        if [ ! -d "$dir" ]; then
            if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
                startup_log "Creating PID directory: $dir"
            fi
            mkdir -p "$dir"
        fi
        
        # Set explicit and consistent ownership and permissions
        chown -R nut:nut "$dir"
        chmod 770 "$dir"
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Set permissions for $dir: owner=nut:nut, mode=770"
        fi
    done
    
    # Create specific PID directory for upsmon if it doesn't exist
    if [ ! -d "/run/nut" ]; then
        mkdir -p "/run/nut"
        chown -R nut:nut "/run/nut"
        chmod 770 "/run/nut"
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Created /run/nut directory for upsmon PID files"
        fi
    fi
    
    # Ensure symbolic link exists for consistent paths
    if [ ! -L "/run/nut" ] && [ ! -d "/run/nut" ]; then
        ln -sf "$NUT_RUN_DIR" /run/nut
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Created symbolic link from $NUT_RUN_DIR to /run/nut"
        fi
    fi
    
    # Cleanup any stale PID files
    find "$NUT_RUN_DIR" /run -name "*.pid" -type f -delete
    if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
        startup_log "Cleaned up stale PID files"
    fi
}

# Function to setup NUT directory permissions
setup_nut_directories() {
    startup_log "Setting up NUT directories..."
    mkdir -p "$NUT_RUN_DIR" "$NUT_CONFIG_DIR" "$NUT_LOG_DIR"
    # Best-effort: bind-mounted NAS shares may refuse chown/chmod (ACLs).
    chown -R nut:nut "$NUT_RUN_DIR" "$NUT_CONFIG_DIR" "$NUT_LOG_DIR" 2>/dev/null \
        || startup_log "NOTE: could not chown NUT directories (ACL-managed share?)"
    chmod 750 "$NUT_RUN_DIR" "$NUT_CONFIG_DIR" 2>/dev/null || true
    chmod 755 "$NUT_LOG_DIR" 2>/dev/null || true
    startup_log "NUT directories prepared with correct permissions"
}

# Function to setup email directory and file permissions
setup_email_config() {
    startup_log "Generating email configuration..."
    cat > /etc/msmtprc << EOF
# Set default values for all following accounts.
defaults
auth           on
tls            on
tls_trust_file /etc/ssl/certs/ca-certificates.crt
logfile        /var/log/msmtp.log

# Mail account configuration
account        default
host           ${SMTP_HOST:-localhost}
port           ${SMTP_PORT:-25}
from           ${NOTIFY_FROM:-ups@localhost}
user           ${SMTP_USER:-}
password       ${SMTP_PASS:-}
EOF

    chmod 640 /etc/msmtprc 2>/dev/null || true
    chown root:nut /etc/msmtprc 2>/dev/null || true
    startup_log "Email configuration completed"
}

# Function to detect USB devices
detect_usb_devices() {
    startup_log "Detecting USB devices..."
    lsusb 2>/dev/null || startup_log "WARNING: lsusb command not found or failed"
}

# Grant unprivileged runtime users access through host device group IDs.
# This avoids changing permissions on bind-mounted host USB device nodes.
configure_usb_runtime_groups() {
    local usb_gids gid group_name runtime_user

    if [ ! -d "/dev/bus/usb" ]; then
        startup_log "WARNING: USB bus is not mounted; nut-scanner cannot discover local USB devices"
        return 0
    fi

    usb_gids=$(
        {
            find /dev/bus/usb -type c -printf '%G\n' 2>/dev/null
            printf '%s\n' "${NUTIFY_USB_GID:-}"
        } | awk '/^[0-9]+$/ { seen[$1] = 1 } END { for (gid in seen) print gid }'
    )

    if [ -z "$usb_gids" ]; then
        startup_log "WARNING: No USB device group IDs were found"
        return 0
    fi

    for gid in $usb_gids; do
        if [ "$gid" = "0" ]; then
            startup_log "WARNING: Refusing to add runtime users to USB GID 0 (root); configure a dedicated host udev group"
            continue
        fi

        group_name=$(getent group "$gid" | cut -d: -f1 | head -n1)
        if [ -z "$group_name" ]; then
            group_name="nutify-usb-$gid"
            groupadd -g "$gid" "$group_name" 2>/dev/null || {
                startup_log "WARNING: Unable to create USB access group for GID $gid"
                continue
            }
        fi

        for runtime_user in "${NUTIFY_WEB_USER:-nut}" "${NUT_SERVICE_USER:-nut}"; do
            if id "$runtime_user" >/dev/null 2>&1; then
                usermod -a -G "$group_name" "$runtime_user" || {
                    startup_log "WARNING: Unable to grant $runtime_user USB group $gid"
                    continue
                }
            fi
        done
        startup_log "USB runtime access configured for device group GID $gid"
    done
}

# USB access check. Nutify no longer modifies the host USB bind mount
# (the old `chown -R root:nut /dev/bus/usb; chmod -R o+rw` made every USB
# device on the host world-writable) and no longer sets the setuid bit on
# upsc/upscmd/upsrw. Access is granted via configure_usb_runtime_groups
# (host device GIDs / NUTIFY_USB_GID); this only explains what to do when
# that cannot work.
fix_usb_permissions() {
    local root_only

    # Undo setuid left by older images/runs (best-effort; the commands run
    # as the unprivileged runtime user and do not need it).
    chmod u-s /usr/bin/upsc /usr/bin/upscmd /usr/bin/upsrw 2>/dev/null || true

    case "${SKIP_PERMCHECK,,}" in
        true|1|yes)
            startup_log "Skipping USB permission checks (SKIP_PERMCHECK=${SKIP_PERMCHECK})"
            return 0
            ;;
    esac

    if [ ! -d "/dev/bus/usb" ]; then
        startup_log "WARNING: Directory /dev/bus/usb not found!"
        return 0
    fi

    startup_log "USB device permissions are left unchanged (access is granted through device group membership)"

    # Device nodes owned by group root and not world-accessible cannot be
    # reached by the runtime user through group membership.
    root_only=$(find /dev/bus/usb -type c -group 0 ! -perm -o=rw 2>/dev/null | wc -l)
    if [ "${root_only:-0}" -gt 0 ] && [ -z "${NUTIFY_USB_GID:-}" ]; then
        startup_log "WARNING: $root_only USB device node(s) are root-group only; the 'nut' user may not reach a USB UPS"
        echo "⚠️  $root_only USB device node(s) under /dev/bus/usb belong to group root (GID 0)."
        echo "   Nutify does not chmod/chown host devices. To give the UPS driver access:"
        echo "   - add a host udev rule giving your UPS a dedicated group, e.g. /etc/udev/rules.d/62-nut-usbups.rules:"
        echo "       SUBSYSTEM==\"usb\", ATTR{idVendor}==\"<vendor id>\", ATTR{idProduct}==\"<product id>\", MODE=\"0660\", GROUP=\"<group>\""
        echo "     then run 'udevadm control --reload && udevadm trigger' and replug the UPS; and/or"
        echo "   - set NUTIFY_USB_GID to the host GID that owns the UPS device"
        echo "     ('stat -c %g /dev/bus/usb/<bus>/<device>' on the host, see 'lsusb')."
    fi
    return 0
}

# Clean up existing PID files to prevent conflicts
cleanup_pid_files() {
    startup_log "Cleaning up existing PID files..."
    find "$NUT_RUN_DIR" /run -name "*.pid" -type f -delete
    rm -f "$NUT_RUN_DIR"/* 2>/dev/null
}

# Function to cleanup socat processes and sockets
cleanup_socat() {
    # Kill all existing socat processes
    pkill -9 socat 2>/dev/null || true
    # Remove existing socket
    rm -f /tmp/ups_events.sock
    if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
        startup_log "Cleaned up existing socat processes and socket"
    fi
} 
