"""
Admin Panel route protection (Task 17; made cheaper in Task 64).

On every protected request:
1. An access_token must be in the Flask session, else the user goes to the login page.
2. The token is checked with Supabase Auth (one get_user call) only when needed: when the last
   good check is older than AUTH_RECHECK_SECONDS (default 300, 0 = every request), when there
   was no check yet in this session, or when the token itself has expired. A rejected token
   clears the admin session keys and redirects to the login page, exactly as before. The time
   of the last good check is stored in the signed Flask session (AUTH_CHECKED_KEY), so a user
   cannot move it.
3. Between checks the session is trusted, and the token is only put on the shared Supabase
   client: no network call and no new HTTP client.

The token is put on the shared client on EVERY request, before the view runs, so a query never
runs with the token of an earlier request or of another user. Row level security and the audit
triggers (auth.uid()) keep seeing the real staff user. Before Task 64 this decorator called
set_session (which already calls get_user) and then get_user again, and set_session made
supabase-py throw away and rebuild its HTTP client on every page.
"""
import base64
import json
import time
from functools import wraps

from flask import current_app, flash, redirect, session, url_for

from app.supabase_client import supabase

# Time (epoch seconds) of the last successful login check, kept in the Flask session.
AUTH_CHECKED_KEY = 'auth_checked_at'
DEFAULT_RECHECK_SECONDS = 300

# Flask session keys owned by the Admin Panel. Logout and session expiry
# remove only these, so a supplier portal session in the same browser is
# left untouched (Task 35 / 36).
ADMIN_SESSION_KEYS = ('access_token', 'refresh_token', 'user_email', 'payment_form_token',
                      'sale_form_token', AUTH_CHECKED_KEY)

SESSION_EXPIRED_MSG = 'Your session has expired. Please sign in again.'


def token_expiry(access_token):
    """The exp claim of a JWT (epoch seconds), read locally without verifying it, else None."""
    try:
        payload = access_token.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get('exp')
    except Exception:
        return None
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    return float(exp)


def needs_full_check(checked_at, access_token, now, interval):
    """
    True when the login must be checked with Supabase Auth on this request: no earlier check,
    a check older than `interval` seconds (or dated in the future), interval 0, or a token
    that has expired or whose expiry cannot be read.
    """
    if isinstance(checked_at, bool) or not isinstance(checked_at, (int, float)):
        return True
    if interval <= 0 or checked_at > now or now - checked_at >= interval:
        return True
    expires_at = token_expiry(access_token)
    return expires_at is None or expires_at <= now


def apply_user_token(client, token):
    """
    Make every later call on the shared client run as `token`, without a network call and
    without building a new HTTP client: the REST client and, if it was already created, the
    storage client get the new Authorization header in place. Clients created later read it
    from client.options.headers.
    """
    header = f'Bearer {token}'
    options = getattr(client, 'options', None)
    if options is not None:
        options.headers['Authorization'] = header
    postgrest = getattr(client, '_postgrest', None)
    if postgrest is not None:
        postgrest.auth(token)
    storage = getattr(client, '_storage', None)
    if storage is not None:
        storage.session.headers['Authorization'] = header
    if getattr(client, '_functions', None) is not None:
        client._functions = None          # unused by the app; rebuilt from options if ever needed


def recheck_seconds():
    try:
        return max(0, int(current_app.config.get('AUTH_RECHECK_SECONDS', DEFAULT_RECHECK_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_RECHECK_SECONDS


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        access_token = session.get('access_token')
        if not access_token:
            return redirect(url_for('auth.login'))

        now = time.time()
        if needs_full_check(session.get(AUTH_CHECKED_KEY), access_token, now, recheck_seconds()):
            try:
                user_response = supabase.auth.get_user(access_token)
                if not user_response or not user_response.user:
                    raise Exception('Session invalid or expired.')
            except Exception:
                for key in ADMIN_SESSION_KEYS:
                    session.pop(key, None)
                flash(SESSION_EXPIRED_MSG, 'warning')
                return redirect(url_for('auth.login'))
            session[AUTH_CHECKED_KEY] = now

        apply_user_token(supabase, access_token)
        return f(*args, **kwargs)
    return decorated_function
