"""Eve (bootstrap config) and Pandora (service locator)."""
from core import app, Response, BASE, log


@app.route('GET', '/v1/config/{client_id}/datacenters/{dc}/urls')
def eve_urls(req):
    # Foxy FederationEnvironment: the PC client needs at least "federation", the Android client "pandora".
    # "gdid" (device id service) is looked up here as well by the Android client.
    return {'federation': BASE, 'federation-internal': BASE, 'pandora': BASE, 'gdid': BASE, 'status': 'none'}


@app.route('GET', '/locate')
def pandora_locate(req):
    service = req.query.get('service', '')
    log('pandora locate', service)
    return Response(200, BASE, ctype='text/plain')       # every service lives on the same host, no path prefix
