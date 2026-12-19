"""Janus - authentication/authorization (Foxy "auth" service)."""
import time
from core import app, Response, log
import store

TOKEN_TTL = 7 * 24 * 3600


def _auth_response(user, scope):
    access = store.new_token(user['fed_id'], 'access')
    refresh = store.new_token(user['fed_id'], 'refresh')
    return {
        'access_token': access,
        'refresh_token': refresh,
        'token_type': 'bearer',
        'expires_in': TOKEN_TTL,
        'expiration': time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime(time.time() + TOKEN_TTL)),
        'scope': scope,
        'fed_id': user['fed_id'],
        'linked_credentials': user['credentials'],
    }


@app.route('POST', '/v2/users/{credential}/authorize')
def authorize(req):
    params = dict(req.query); params.update(req.form())
    user = store.get_or_create_user(req.params['credential'])
    return _auth_response(user, params.get('scope', ''))


def current_user(req):
    return store.user_by_token(req.headers.get('access-token', '') or req.query.get('access_token', ''))


@app.route('GET', '/v2/users/me')
def my_account(req):
    user = current_user(req)
    if not user:
        return Response(401, {'error': 'invalid_token'})
    return {
        'account': user['fed_id'],
        'fed_id': user['fed_id'],
        'credentials': user['credentials'],
        'linked_credentials': user['credentials'],
        'created': time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime(user.get('created', 0))),
    }


@app.route('POST', '/v1/token/encrypt')
def encrypt_token(req):
    # Real janus encrypts the access token with the game server's key + nonce.  The emulator's
    # controller only needs to recognise the user, so the "encrypted" token is the token itself.
    params = dict(req.query); params.update(req.form())
    return Response(200, params.get('access_token', ''), ctype='text/plain')


@app.route('POST', '/v2/users/me/refresh_token/authorize')
def refresh(req):
    params = dict(req.query); params.update(req.form())
    user = store.user_by_token(params.get('refresh_token', '')) or store.user_by_token(params.get('access_token', ''))
    if not user:
        return Response(401, {'error': 'invalid_token'})
    return _auth_response(user, params.get('scope', ''))
