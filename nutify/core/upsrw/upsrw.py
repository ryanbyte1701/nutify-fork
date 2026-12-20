"""Upsrw Module.

Implements core runtime logic and helpers used by this feature.
"""

import subprocess
import time
import re
from flask import current_app
from ..db.ups import db, data_lock
from ..db.ups.utils import ups_config
from core.logger import ups_logger as logger
from ..socket import notify_variable_update
from core.multi_nut.target_scope import apply_target_scope, resolve_settings_target_id

logger.info("🌑 Initializing upsrw")

# Initialize UPSVariable from ModelClasses
UPSVariable = None

def _init_models_if_needed():
    """Initialize UPSVariable model from ModelClasses if needed"""
    global UPSVariable
    if UPSVariable is None:
        # Check if we can get the model from the db.ModelClasses namespace
        if hasattr(db, 'ModelClasses') and hasattr(db.ModelClasses, 'UPSVariable'):
            UPSVariable = db.ModelClasses.UPSVariable
            logger.debug("📚 UPSVariable model initialized from db.ModelClasses")
        else:
            # Fall back to using core.db.models if ModelClasses isn't initialized
            from core.db.models import init_models
            # Use the CACHE_TIMEZONE from the Flask app
            init_models(db, lambda: current_app.CACHE_TIMEZONE)
            
            # Try again to get the model
            if hasattr(db, 'ModelClasses') and hasattr(db.ModelClasses, 'UPSVariable'):
                UPSVariable = db.ModelClasses.UPSVariable
                logger.debug("📚 UPSVariable model initialized after init_models")
            else:
                logger.error("❌ Failed to initialize UPSVariable model")


def _apply_variable_scope(query, target_id=None):
    """Apply target scope when UPSVariable supports target_id."""
    _init_models_if_needed()
    scoped_target_id = resolve_settings_target_id(target_id)
    if UPSVariable is not None and hasattr(UPSVariable, 'target_id'):
        return apply_target_scope(UPSVariable, query, scoped_target_id), scoped_target_id
    return query, scoped_target_id


def _is_valid_variable_name(name):
    """Return True when variable name is compatible with upsrw syntax."""
    candidate = str(name or '').strip()
    return bool(re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', candidate))


def _contains_control_chars(value):
    """Return True when value contains control characters that should be rejected."""
    text_value = str(value)
    return any(ord(char) < 32 for char in text_value)

_OPTION_RE = re.compile(r'^Option:\s*"(?P<option>[^"]*)"(?P<selected>\s+SELECTED)?\s*$')
_RANGE_RE = re.compile(r'^\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*$')


def parse_upsrw_output(output):
    """Parse `upsrw <ups>` output into variable dictionaries.

    Besides name/description/type/value/max_length each variable carries
    ``options`` (allowed values of ENUM variables) and ``ranges``
    (``[{'min': .., 'max': ..}]`` for RANGE variables). upsrw prints no
    ``Value:`` line for ENUM/RANGE types, so the SELECTED option becomes the
    value (#218).
    """
    variables = []
    current_var = None

    def finish(var):
        if var is None:
            return
        if not var['value'] and var['type'].upper().startswith('ENUM') and var['selected']:
            var['value'] = var['selected']
        var.pop('selected', None)
        variables.append(var)

    for raw_line in str(output or '').split('\n'):
        line = raw_line.strip()
        if not line:
            continue

        # New variable starts with [name]
        if line.startswith('[') and line.endswith(']'):
            finish(current_var)
            current_var = {
                'name': line[1:-1],
                'value': '',
                'description': '',
                'type': '',
                'max_length': '',
                'options': [],
                'ranges': [],
                'selected': '',
            }
            continue
        if current_var is None:
            continue
        if line.startswith('Type:'):
            current_var['type'] = line.split(':', 1)[1].strip()
        elif line.startswith('Maximum length:'):
            current_var['max_length'] = line.split(':', 1)[1].strip()
        elif line.startswith('Value:'):
            current_var['value'] = line.split(':', 1)[1].strip()
        elif line.startswith('Option:'):
            match = _OPTION_RE.match(line)
            if not match:
                continue
            option = match.group('option')
            if current_var['type'].upper().startswith('RANGE'):
                range_match = _RANGE_RE.match(option)
                if range_match:
                    low, high = (float(item) for item in range_match.groups())
                    current_var['ranges'].append({
                        'min': int(low) if low.is_integer() else low,
                        'max': int(high) if high.is_integer() else high,
                    })
            else:
                if option not in current_var['options']:
                    current_var['options'].append(option)
                if match.group('selected'):
                    current_var['selected'] = option
        elif not current_var['description']:
            # Description is the first free-text line after the name
            current_var['description'] = line

    finish(current_var)
    return variables


def get_ups_variables(target_id=None):
    """
    Get the list of available UPS variables for the selected UPS
    Returns: list of dictionaries with name, value, description
    """
    try:
        from core.upscmd.endpoint import resolve_endpoint
        from core.multi_nut.target_scope import resolve_settings_target_id

        try:
            ups_target, UPS_USER, UPS_PASSWORD = resolve_endpoint(resolve_settings_target_id(target_id))
        except RuntimeError as exc:
            logger.error(str(exc))
            return []

        logger.info(f"Interrogation of variables for UPS {ups_target}")

        cmd = ['upsrw']
        if UPS_USER and UPS_PASSWORD:
            cmd.extend(['-u', UPS_USER, '-p', UPS_PASSWORD])
        cmd.append(ups_target)

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        
        if result.returncode != 0:
            logger.error(f"Error in the execution of upsrw: {result.stderr}")
            return []
            
        logger.debug(f"Output raw upsrw:\n{result.stdout}")
        
        variables = parse_upsrw_output(result.stdout)
            
        logger.info(f"Found {len(variables)} UPS variables")
        return variables
        
    except Exception as e:
        logger.error(f"Error in the recovery of UPS variables: {str(e)}")
        return []

def set_ups_variable(name, value, target_id=None):
    """
    Set the value of a UPS variable
    Parameters:
        name: name of the variable
        value: new value
    Returns: (success, message)
    """
    try:
        if not _is_valid_variable_name(name):
            return False, "Invalid variable name"
        if _contains_control_chars(value):
            return False, "Invalid variable value"

        safe_name = str(name).strip()
        safe_value = str(value)

        # First read the current value
        old_value = None
        variables = get_ups_variables(target_id)
        for var in variables:
            if var['name'] == safe_name:
                old_value = var['value']
                break
                
        if old_value is None:
            return False, f"Variable {safe_name} not found"
            
        from core.upscmd.endpoint import resolve_endpoint
        from core.multi_nut.target_scope import resolve_settings_target_id

        try:
            ups_target, UPS_USER, UPS_PASSWORD = resolve_endpoint(resolve_settings_target_id(target_id))
        except RuntimeError as exc:
            logger.error(str(exc))
            return False, str(exc)

        # Execute the set command
        cmd = ['upsrw']
        if UPS_USER and UPS_PASSWORD:
            cmd.extend(['-u', UPS_USER, '-p', UPS_PASSWORD])
        cmd.extend(['-s', f"{safe_name}={safe_value}", ups_target])

        from core.upscmd.endpoint import redact_command

        logger.debug(f"Execution of command: {redact_command(cmd)}")

        result = subprocess.run(cmd, capture_output=True, text=True)
        logger.debug(f"Command output: stdout={result.stdout}, stderr={result.stderr}")

        # upsrw exits with status 0 when upsd accepts the write; do not
        # depend on the exact text it prints
        if result.returncode == 0:
            logger.info(f"Command executed successfully for {safe_name}={safe_value}")
            
            # Ensure UPSVariable model is initialized
            _init_models_if_needed()
            
            # Register the modification in the database
            with data_lock:
                modification = UPSVariable(
                    name=safe_name,
                    old_value=old_value,
                    new_value=safe_value,
                    success=True
                )
                if hasattr(modification, 'target_id'):
                    modification.target_id = resolve_settings_target_id(target_id)
                db.session.add(modification)
                db.session.commit()
            
            # Notify via websocket
            notify_variable_update({
                'name': safe_name,
                'value': safe_value,
                'success': True,
                'target_id': resolve_settings_target_id(target_id),
            })
            
            # Wait for the UPS to update the value (up to 3 attempts)
            max_attempts = 3
            for attempt in range(max_attempts):
                time.sleep(1)  # Wait 1 second between attempts
                
                new_variables = get_ups_variables(target_id)
                for var in new_variables:
                    if var['name'] == safe_name and var['value'] == safe_value:
                        logger.info(f"Value updated correctly after {attempt + 1} attempts")
                        return True, "Variable updated successfully"
                
                logger.debug(f"Attempt {attempt + 1}: value not yet updated")
            
            logger.warning(f"The value was not updated after {max_attempts} attempts")
            return True, "Command sent successfully, but the value may take time to update"
            
        elif result.returncode != 0:
            logger.error(f"Error in the execution of upsrw: {result.stderr}")
            return False, f"Error: {result.stderr}"

        return False, "Error updating the variable"
            
    except Exception as e:
        logger.error(f"Error setting variable {safe_name if 'safe_name' in locals() else name}: {str(e)}")
        return False, str(e)

def get_variable_history(variable_name=None, target_id=None):
    """Get the history of variable changes
    
    Args:
        variable_name (str, optional): Name of the variable to filter. If None, returns all variables.
    
    Returns:
        list: List of dictionaries with the history of changes
    """
    try:
        # Ensure UPSVariable model is initialized
        _init_models_if_needed()
        
        with data_lock:
            scoped_query, _ = _apply_variable_scope(UPSVariable.query, target_id)
            query = scoped_query
            
            # Filter by variable name if provided
            if variable_name:
                query = query.filter(UPSVariable.name == variable_name)
                
            history = query.order_by(
                UPSVariable.timestamp_utc.desc()
            ).limit(100).all()
            
            return [{
                'name': h.name,
                'old_value': h.old_value,
                'new_value': h.new_value,
                'timestamp': h.timestamp_utc.isoformat(),
                'success': h.success,
                'target_id': getattr(h, 'target_id', None),
            } for h in history]
            
    except Exception as e:
        logger.error(f"Error retrieving history: {str(e)}")
        return []

def clear_variable_history(target_id=None):
    """Clear the history of changes"""
    try:
        # Ensure UPSVariable model is initialized
        _init_models_if_needed()
        
        with data_lock:
            scoped_query, _ = _apply_variable_scope(UPSVariable.query, target_id)
            scoped_query.delete(synchronize_session=False)
            db.session.commit()
        return True
    except Exception as e:
        logger.error(f"Error clearing history: {str(e)}")
        return False 
