"""Telemetry and other endpoints the client does not need real answers from."""
from core import app, Response


@app.route('GET', '/assign_global_id')
def gdid_assign(req):
    # Identifiers lib: Gameloft Device ID, a plain decimal number derived from the device's hdidfv.
    import zlib
    hd = req.query.get('hdidfv', 'unknown')
    gdid = 1000000000000 + (zlib.crc32(hd.encode()) & 0x7fffffff)
    return Response(200, str(gdid), ctype='text/plain')


@app.route('POST', '/connectionstatus')
def oct_connection_status(req):
    return Response(200, 'OK\n', ctype='text/plain')


@app.route('POST', '/binary')
def glot_tracking(req):
    # GLOT v3 analytics batches; nothing to do with them
    return Response(200, '', ctype='text/plain')
