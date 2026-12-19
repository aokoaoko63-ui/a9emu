"""Shared singletons: the HTTP app and configuration."""
from httpd import Server, Response, log  # noqa: F401

HOST = '127.0.0.1'
PORT = 18080
BASE = 'http://%s:%d' % (HOST, PORT)

CTRL_TCP_PORT = 18081      # Anubis controller / game server raw TCP

app = Server()

# hot-reloadable raw TCP handlers: name -> async fn(reader, writer)
tcp_handlers = {}
