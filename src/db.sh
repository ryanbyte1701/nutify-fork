#!/bin/bash

# Database utility functions
# This file contains all database permission management functions

# Source common variables
SCRIPT_DIR="/usr/local/bin"
. "$SCRIPT_DIR/common.sh"

# Function to ensure database permissions
ensure_database_permissions() {
    if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
        startup_log "Checking database permissions..."
    fi
    
    # Set the specific database path based on custom instructions
    DB_PATH="$APP_DIR/instance/nutify.db.sqlite"
    
    if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
        startup_log "Database path: $DB_PATH"
    fi
    
    # instance/ is writable by the runtime user, so never follow symlinks
    # here: a planted instance/nutify.db.sqlite -> /etc/shadow would
    # otherwise be chown'ed to nut by this root-run script.
    DB_DIR=$(dirname "$DB_PATH")
    if [ -L "$DB_DIR" ] || [ -L "$DB_PATH" ]; then
        startup_log "WARNING: $DB_PATH (or its directory) is a symlink; not changing its permissions"
        return 0
    fi

    # Check if database file exists
    if [ -f "$DB_PATH" ]; then
        # Check permissions
        PERMS=$(stat -c "%a" "$DB_PATH" 2>/dev/null || stat -f "%OLp" "$DB_PATH" 2>/dev/null)
        OWNER=$(stat -c "%U:%G" "$DB_PATH" 2>/dev/null || stat -f "%Su:%Sg" "$DB_PATH" 2>/dev/null)
        
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Current database permissions: $PERMS, owner: $OWNER"
        fi
        
        # Ensure the database file is writable by nut user
        mode_nofollow 664 "$DB_PATH"
        own_nofollow nut:nut "$DB_PATH"
        
        # Ensure the directory is writable
        mode_nofollow 775 "$DB_DIR"
        own_nofollow nut:nut "$DB_DIR"
        
        # Check for journal and WAL files (symlinks are skipped by the helpers)
        for ext in "-journal" "-wal" "-shm"; do
            if [ -f "${DB_PATH}${ext}" ] && [ ! -L "${DB_PATH}${ext}" ]; then
                mode_nofollow 664 "${DB_PATH}${ext}"
                own_nofollow nut:nut "${DB_PATH}${ext}"
                if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
                    startup_log "Fixed permissions for ${DB_PATH}${ext}"
                fi
            fi
        done
        
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Database permissions updated to 664, owner: nut:nut"
        fi
    else
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Database file not found at $DB_PATH, will be created on first run"
        fi
        
        # Ensure the directory exists and has correct permissions
        mkdir -p "$DB_DIR" 2>/dev/null || true
        mode_nofollow 775 "$DB_DIR"
        own_nofollow nut:nut "$DB_DIR"
        
        if [ "$ENABLE_LOG_STARTUP" = "Y" ]; then
            startup_log "Created database directory with permissions 775, owner: nut:nut"
        fi
    fi
} 