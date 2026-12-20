"""
One retry for Supabase reads after a dropped connection (Task 65).

Every Supabase client the Admin Panel creates (the shared staff client, the service-role client and
the per-request portal clients) talks HTTP/2 through httpx. When the connection under a request is
dropped, httpx raises a connection-level error (ReadError, WriteError, RemoteProtocolError or
ConnectError) within a few milliseconds and with no HTTP status. For a read, sending the request
again is safe, so this module retries it once, on a new connection.

The retry sits in the HTTP transport, so it covers every read in the app without changing any
query code:
  - retried: GET and HEAD (every select, count and auth get_user), and POST calls to the
    read-only database functions in READ_ONLY_RPCS;
  - never retried: any other POST, PATCH, PUT or DELETE (inserts, updates, deletes, sign-in,
    sign-out, write RPCs, storage uploads), errors with an HTTP status (permissions, bad filters)
    and timeouts.
If the retry fails too, the error is raised as before, so pages keep their "unavailable" display.

install_read_retry(client) wraps the REST client now and every time supabase-py rebuilds it
(it does so after sign-in and sign-out), and the auth client.
"""
import logging

import httpx

log = logging.getLogger(__name__)

RETRYABLE_ERRORS = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ConnectError)
READ_METHODS = ('GET', 'HEAD')
# Database functions that only read (STABLE, no writes): safe to send twice.
READ_ONLY_RPCS = ('dashboard_counts', 'is_staff')


def is_read(request):
    """True when sending this request twice cannot change any data."""
    if request.method in READ_METHODS:
        return True
    if request.method == 'POST':
        path = request.url.path.rstrip('/')
        return any(path.endswith('/rest/v1/rpc/' + name) for name in READ_ONLY_RPCS)
    return False


class ReadRetryTransport(httpx.BaseTransport):
    """Wraps an httpx transport: a read that fails on a dropped connection is sent once more."""

    def __init__(self, inner):
        self.inner = inner

    def handle_request(self, request):
        try:
            return self.inner.handle_request(request)
        except RETRYABLE_ERRORS as e:
            if not is_read(request):
                raise
            # Method and path only: no query string, no headers, no token.
            log.warning('Supabase read retried after a dropped connection (%s): %s %s',
                        type(e).__name__, request.method, request.url.path)
            return self.inner.handle_request(request)

    def close(self):
        self.inner.close()


def wrap_http_client(http_client):
    """Put the retry on an httpx.Client (once; calling it again changes nothing)."""
    if http_client is None or isinstance(http_client._transport, ReadRetryTransport):
        return http_client
    http_client._transport = ReadRetryTransport(http_client._transport)
    return http_client


def install_read_retry(client):
    """Install the read retry on a supabase-py Client: REST (now and after every rebuild) and auth."""
    if getattr(client, '_read_retry_installed', False):
        return client
    original_init = client._init_postgrest_client

    def init_postgrest_client(*args, **kwargs):
        postgrest = original_init(*args, **kwargs)
        wrap_http_client(postgrest.session)
        return postgrest

    client._init_postgrest_client = init_postgrest_client
    if getattr(client, '_postgrest', None) is not None:
        wrap_http_client(client._postgrest.session)
    auth = getattr(client, 'auth', None)
    wrap_http_client(getattr(auth, '_http_client', None))
    client._read_retry_installed = True
    return client
