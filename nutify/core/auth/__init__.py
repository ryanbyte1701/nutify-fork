"""
Authentication Module

This module provides authentication functionality for the Nutify application.
It handles login/logout, session management, and authentication decorators.
"""

from functools import wraps
from flask import session, request, jsonify, redirect, url_for
from typing import Optional, Dict, Any
import os
import secrets
try:
    from flask_login import (
        LoginManager,
        current_user as flask_current_user,
        login_user as flask_login_user,
        logout_user as flask_logout_user,
    )
except Exception:  # pragma: no cover - optional dependency guard
    LoginManager = None
    flask_current_user = None
    flask_login_user = None
    flask_logout_user = None

# These will be set during initialization
LoginAuth = None
logger = None
login_manager = LoginManager() if LoginManager else None
_user_loader_registered = False


def _mark_auth_metadata(func, kind: str, detail: str = ''):
    """Attach auth metadata so runtime route introspection can classify access rules."""
    setattr(func, '_nutify_auth_kind', str(kind or '').strip())
    setattr(func, '_nutify_auth_detail', str(detail or '').strip())
    return func


def _ensure_user_loader_registered() -> None:
    """Register a safe Flask-Login user_loader (works even before DB auth model is ready)."""
    global _user_loader_registered
    if not login_manager or _user_loader_registered:
        return

    @login_manager.user_loader
    def _load_user_by_id(user_id):
        if not LoginAuth:
            return None
        try:
            user = LoginAuth.query.filter_by(id=int(user_id), is_active=True).first()
        except Exception:
            return None
        # Revoke sessions issued before a password/role/status change.
        if user is not None and session.get('auth_sig') != account_signature(user):
            return None
        return user

    _user_loader_registered = True


def account_signature(user) -> str:
    """Short fingerprint of the security-relevant account state.

    Stored in the session at login; any change to the password hash, role,
    admin flag or active flag makes existing sessions invalid.
    """
    import hashlib

    material = '|'.join([
        str(getattr(user, 'id', '')),
        str(getattr(user, 'password_hash', '')),
        str(getattr(user, 'role', '')),
        str(bool(getattr(user, 'is_admin', False))),
        str(bool(getattr(user, 'is_active', False))),
    ])
    return hashlib.sha256(material.encode('utf-8')).hexdigest()[:32]


def _get_env_flag(name: str) -> bool:
    """Check if an environment variable is set to a truthy value."""
    value = os.getenv(name, '').strip().lower()
    return value in {'1', 'true', 'yes', 'on'}

def is_auth_disabled() -> bool:
    """Check if login is turned off (AUTH_ENABLED=false or legacy DISABLE_AUTH=true)."""
    from .network_policy import auth_enabled

    return not auth_enabled()

def init_auth_module(login_model, auth_logger=None):
    """
    Initialize the authentication module with the LoginAuth model and logger.
    
    Args:
        login_model: The LoginAuth model class
        auth_logger: Logger instance for authentication operations
    """
    global LoginAuth, logger
    LoginAuth = login_model
    logger = auth_logger

    _ensure_user_loader_registered()

    if logger:
        logger.info("🔐 Authentication module initialized")


def _sync_session_from_user(user) -> None:
    """Keep legacy session fields in sync with authenticated user."""
    if not user:
        return
    session['user_id'] = user.id
    session['username'] = user.username
    session['last_login'] = user.last_login.isoformat() if user.last_login else None
    session['role'] = getattr(user, 'role', 'administrator' if user.id == 1 else 'user')
    session.permanent = True

def is_authenticated() -> bool:
    """
    Check if the current user is authenticated.
    
    Returns:
        bool: True if user is authenticated, False otherwise
    """
    if is_auth_disabled():
        return True
    try:
        if flask_current_user is not None and getattr(flask_current_user, 'is_authenticated', False):
            _sync_session_from_user(flask_current_user)
            return True
    except Exception:
        pass
    # No fallback to raw session keys: a deleted, disabled or changed account
    # must not stay logged in through a still-valid cookie.
    return False

def get_current_user() -> Optional[Dict[str, Any]]:
    """
    Get the current authenticated user information.
    
    Returns:
        dict: User information if authenticated, None otherwise
    """
    if is_auth_disabled():
        return {
            'id': 1,
            'username': 'admin',
            'last_login': None,
            'role': 'administrator'
        }
    try:
        if flask_current_user is not None and getattr(flask_current_user, 'is_authenticated', False):
            _sync_session_from_user(flask_current_user)
    except Exception:
        pass
    if not is_authenticated():
        return None
    
    return {
        'id': session.get('user_id'),
        'username': session.get('username'),
        'last_login': session.get('last_login'),
        'role': session.get('role', 'administrator' if session.get('user_id') == 1 else 'user')
    }

def is_admin() -> bool:
    """
    Check if the current user is an admin.
    Admin is determined by role/is_admin flags.
    
    Returns:
        bool: True if current user is admin, False otherwise
    """
    if is_auth_disabled():
        return True

    if not is_authenticated():
        return False

    session_role = str(session.get('role', '')).strip().lower()

    # Authoritative check from database (no trust in the cookie's role).
    user_id = session.get('user_id')
    if not user_id or not LoginAuth:
        return False

    try:
        user = LoginAuth.query.filter_by(id=user_id, is_active=True).first()
        if not user:
            return False

        role = str(getattr(user, 'role', '')).strip().lower()
        is_admin_flag = bool(getattr(user, 'is_admin', False))
        is_user_admin = role == 'administrator' or is_admin_flag

        # Keep session role aligned with DB.
        if is_user_admin and session_role != 'administrator':
            session['role'] = 'administrator'
        elif not is_user_admin and session_role == 'administrator':
            session['role'] = role or 'user'

        return is_user_admin
    except Exception as exc:
        if logger:
            logger.error(f"🔐 Error checking admin role: {str(exc)}")
        return False

def login_authenticated_user(user, auth_method: str = 'local'):
    """Establish a fresh session for an already authenticated active user."""
    if not user or not getattr(user, 'is_active', False):
        return None
    session.clear()
    if flask_login_user is not None:
        flask_login_user(user, remember=False, fresh=True)
    _sync_session_from_user(user)
    session['auth_sig'] = account_signature(user)
    session['auth_method'] = str(auth_method or 'local')
    return user


def login_user(username: str, password: str) -> bool:
    """
    Authenticate and login a user.
    
    Args:
        username: Username for authentication
        password: Password for authentication
        
    Returns:
        bool: True if login successful, False otherwise
    """
    if not LoginAuth:
        if logger:
            logger.error("🔐 LoginAuth model not initialized")
        return False
    
    user = LoginAuth.authenticate_user(username, password)
    if user:
        login_authenticated_user(user, auth_method='local')
        
        if logger:
            logger.info(f"🔐 User {username} logged in successfully")
        return True
    
    if logger:
        logger.warning(f"🔐 Failed login attempt for user: {username}")
    return False

def logout_user() -> None:
    """Logout the current user by clearing the session."""
    username = session.get('username', 'unknown')
    if flask_logout_user is not None:
        try:
            flask_logout_user()
        except Exception:
            pass
    session.clear()
    
    if logger:
        logger.info(f"🔐 User {username} logged out")

def require_auth(f):
    """
    Decorator to require authentication for a route.
    
    Args:
        f: The function to decorate
        
    Returns:
        The decorated function
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if is_auth_disabled():
            return f(*args, **kwargs)

        # First check if login system is configured
        if not is_login_configured():
            if request.is_json:
                return jsonify({'error': 'Login system not configured'}), 503
            else:
                return redirect(url_for('auth.setup'))
        
        if not is_authenticated():
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            else:
                return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return _mark_auth_metadata(decorated_function, 'session')

def require_auth_json(f):
    """
    Decorator to require authentication for JSON API routes.
    
    Args:
        f: The function to decorate
        
    Returns:
        The decorated function
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if is_auth_disabled():
            return f(*args, **kwargs)

        # First check if login system is configured
        if not is_login_configured():
            return jsonify({'error': 'Login system not configured'}), 503
        
        if not is_authenticated():
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return _mark_auth_metadata(decorated_function, 'session', 'JSON session auth')

def require_admin(f):
    """
    Decorator to require admin privileges for a route.
    
    Args:
        f: The function to decorate
        
    Returns:
        The decorated function
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if is_auth_disabled():
            return f(*args, **kwargs)

        # First check if login system is configured
        if not is_login_configured():
            if request.is_json:
                return jsonify({'error': 'Login system not configured'}), 503
            else:
                return redirect(url_for('auth.setup'))
        
        if not is_authenticated():
            if request.is_json:
                return jsonify({'error': 'Authentication required'}), 401
            else:
                return redirect(url_for('auth.login'))
        
        if not is_admin():
            if request.is_json:
                return jsonify({'error': 'Admin privileges required'}), 403
            else:
                return redirect(url_for('auth.login'))
        
        return f(*args, **kwargs)
    return _mark_auth_metadata(decorated_function, 'admin')

def require_permission(page_name):
    """
    Decorator to require specific page permission for a route.
    
    Args:
        page_name: The name of the page permission to check
        
    Returns:
        The decorated function
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if is_auth_disabled():
                return f(*args, **kwargs)

            # First check if login system is configured
            if not is_login_configured():
                if request.is_json:
                    return jsonify({'error': 'Login system not configured'}), 503
                else:
                    return redirect(url_for('auth.setup'))
            
            if not is_authenticated():
                if request.is_json:
                    return jsonify({'error': 'Authentication required'}), 401
                else:
                    return redirect(url_for('auth.login'))
            
            # Admin can access everything
            if is_admin():
                if logger:
                    logger.debug(f"🔐 Admin access granted to {page_name}")
                return f(*args, **kwargs)
            
            # Check user permissions
            current_user = get_current_user()
            if not current_user:
                if logger:
                    logger.warning(f"🔐 No current user found for {page_name} access")
                if request.is_json:
                    return jsonify({'error': 'Authentication required'}), 401
                else:
                    return redirect(url_for('auth.login'))
            
            try:
                # Get user permissions
                if not LoginAuth:
                    if logger:
                        logger.error(f"🔐 LoginAuth not available for {page_name} permission check")
                    if request.is_json:
                        return jsonify({'error': 'Permission system not available'}), 500
                    else:
                        return "Access denied", 403
                
                user = LoginAuth.query.filter_by(id=current_user['id'], is_active=True).first()
                if not user:
                    if logger:
                        logger.warning(f"🔐 User {current_user['id']} not found or inactive for {page_name}")
                    if request.is_json:
                        return jsonify({'error': 'User not found'}), 403
                    else:
                        return "Access denied", 403
                
                if user.has_permission(page_name):
                    if logger:
                        logger.debug(f"🔐 Permission granted: user {user.username} access to {page_name}")
                    return f(*args, **kwargs)
                
                # Access denied - user doesn't have permission
                if logger:
                    logger.info(f"🔐 Access denied: user {user.username} lacks permission for {page_name}")
                
                if request.is_json:
                    return jsonify({'error': f'Access denied to {page_name} page'}), 403
                else:
                    return "Access denied", 403
                    
            except Exception as e:
                if logger:
                    logger.error(f"🔐 Exception checking permissions for {page_name}: {str(e)}")
                    import traceback
                    logger.error(f"🔐 Traceback: {traceback.format_exc()}")
                
                if request.is_json:
                    return jsonify({'error': 'Error checking permissions'}), 500
                else:
                    return "Access denied", 403
        
        return _mark_auth_metadata(decorated_function, 'permission', page_name)
    return decorator

def is_login_configured() -> bool:
    """
    Check if login system is configured.
    
    Returns:
        bool: True if login is configured, False otherwise
    """
    if is_auth_disabled():
        return True

    if not LoginAuth:
        # Setup mode never loads the ORM model. Ask the database directly so the
        # setup endpoints do not reopen to everyone once accounts exist.
        return login_accounts_exist()

    try:
        if LoginAuth.is_login_configured():
            return True
    except Exception as e:
        if logger:
            logger.debug(f"🔐 Error checking login configuration: {str(e)}")
    return login_accounts_exist()


def login_accounts_exist() -> bool:
    """True when the database already holds an active login.

    Fails closed: any error other than "no database / no table yet" counts as
    "accounts exist", so a transient DB problem cannot open first-run setup.
    """
    try:
        import sqlite3
        from core.settings import DB_URI

        path = str(DB_URI or '')
        if not path.startswith('sqlite:///'):
            return True
        path = path[len('sqlite:///'):]
        if not os.path.exists(path):
            return False
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=5) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='orm_login'"
            ).fetchone()
            if not exists:
                return False
            row = conn.execute('SELECT COUNT(*) FROM orm_login WHERE is_active = 1').fetchone()
            return bool(row and int(row[0]) > 0)
    except Exception as exc:
        if logger:
            logger.warning(f"🔐 Could not verify login accounts, treating login as configured: {exc}")
        return True

def setup_session_config(app):
    """
    Configure Flask session settings for authentication.
    
    Args:
        app: Flask application instance
    """
    # Generate a secret key if not set
    if not app.config.get('SECRET_KEY'):
        app.config['SECRET_KEY'] = secrets.token_hex(32)
        if logger:
            logger.info("🔐 Generated new secret key for session management")
    
    # Configure session settings
    app.config['SESSION_PERMANENT'] = False
    app.config['PERMANENT_SESSION_LIFETIME'] = 24 * 60 * 60  # 24 hours

    if login_manager:
        _ensure_user_loader_registered()
        login_manager.login_view = 'auth.login'
        login_manager.session_protection = 'basic'
        login_manager.init_app(app)
        if logger:
            logger.info("🔐 Flask-Login initialized")
    
    if logger:
        logger.info("🔐 Session configuration completed") 
