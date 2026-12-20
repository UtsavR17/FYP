import os
from dotenv import load_dotenv

load_dotenv()

# Local development secret. It is used only when FLASK_SECRET_KEY is not set and the app is not
# in production. Production refuses to start without a real key (see below).
DEV_SECRET_KEY = 'dev-fallback-key'

# APP_ENV=production is set on Render. Unset, or any other value, means local development.
APP_ENV = os.environ.get('APP_ENV', '').strip().lower()
IS_PRODUCTION = APP_ENV == 'production'

_secret_key = os.environ.get('FLASK_SECRET_KEY', '')


def _seconds(raw, default):
    """A whole number of seconds from an environment value; blank or invalid gives the default."""
    try:
        return max(0, int(str(raw).strip())) if str(raw).strip() else default
    except ValueError:
        return default
if IS_PRODUCTION and (not _secret_key.strip() or _secret_key == DEV_SECRET_KEY):
    raise RuntimeError(
        'FLASK_SECRET_KEY must be set to a long random value when APP_ENV=production.'
    )


class Config:
    SECRET_KEY = _secret_key or DEV_SECRET_KEY
    # Debug is off unless FLASK_DEBUG=true is set, and it is never on in production.
    DEBUG = (not IS_PRODUCTION) and os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    APP_ENV = APP_ENV
    IS_PRODUCTION = IS_PRODUCTION
    # The session cookie holds the signed-in user's Supabase tokens: keep it away from scripts
    # (HttpOnly), off cross-site requests (Lax) and, in production, on HTTPS only (Secure).
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = IS_PRODUCTION
    # In production one proxy (Render's load balancer) terminates HTTPS in front of the app.
    TRUST_PROXY = IS_PRODUCTION
    SUPABASE_URL = os.environ.get('SUPABASE_URL')
    SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY')
    # Largest request body accepted (Task 49): a 2 MB product image plus the
    # other form fields. Larger requests get a friendly flash (see app/__init__.py).
    MAX_CONTENT_LENGTH = 3 * 1024 * 1024
    # How often a signed-in staff login is checked with Supabase Auth (Task 64). Between checks the
    # session is trusted. Optional, default 300 seconds; 0 checks on every request.
    AUTH_RECHECK_SECONDS = _seconds(os.environ.get('AUTH_RECHECK_SECONDS', ''), 300)
