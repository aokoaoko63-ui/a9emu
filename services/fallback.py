"""Catch-all: anything not implemented yet is logged by the core and answered with 404."""
from core import app, Response, log


@app.route('*', '/**')
def not_implemented(req):
    log('!!! NOT IMPLEMENTED %s %s' % (req.method, req.target))
    return Response(404, {'error': 'not implemented', 'path': req.path})


async def ws_handler(ws):
    log('WS open', ws.req.target)
    while True:
        m = await ws.recv()
        if m is None:
            log('WS closed'); return
        op, data = m
        log('WS <<', op, app.show(data))


app.ws_handler = ws_handler
