"""Osiris (social groups / clubs) and Hermes (inbox) - empty answers for a fresh player."""
from core import app, Response


@app.route('GET', '/v1/accounts/me/requests')
def my_requests(req):
    return []


@app.route('GET', '/v1/accounts/me/requests/sent')
def my_requests_sent(req):
    return []


@app.route('GET', '/v1/messages/{transport}/me')
def my_messages(req):
    return []
