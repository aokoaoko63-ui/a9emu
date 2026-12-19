"""Matchmaker / lobby (Anubis) HTTP side."""
import uuid
from core import app, Response, log, HOST, PORT, CTRL_TCP_PORT

REGION = 'local'


@app.route('GET', '/v1/lobby/regions')
def regions(req):
    return {'matched_region': REGION, 'regions': []}


@app.route('POST', '/v1/rooms/{client_id}/quick_launch')
def quick_launch(req):
    # The business-logic ("fuel") connection is bootstrapped through an Anubis room.
    return {
        'action': 'quick_launch',
        'code': '0',
        'success': True,
        'room_id': uuid.uuid4().hex,
        'controller_host': HOST,
        'controller_tcp_port': CTRL_TCP_PORT,
        'controller_http_port': PORT,
        'controller_https_port': PORT,
        'gs_connection_info': {},
    }
