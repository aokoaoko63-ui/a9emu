"""Minimal asyncio HTTP/1.1 + WebSocket server core (stdlib only)."""
import asyncio, base64, hashlib, json, struct, time, traceback, urllib.parse, zlib, gzip, os, shutil

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
_LOG_PATH = os.path.join(LOG_DIR, 'server.log')
_FULL_LOG_PATH = os.path.join(LOG_DIR, 'server_full.log')
# TEST13: keep a complete diagnostic copy inside data/ so the existing
# Android 'Export saves to a file' action includes it in the ZIP automatically.
# Keep one previous-session copy; game/profile files are not changed.
_EXPORT_DIAG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
os.makedirs(_EXPORT_DIAG_DIR, exist_ok=True)
_EXPORT_DIAG_PATH = os.path.join(_EXPORT_DIAG_DIR, 'a9_server_full_diagnostics.txt')
_EXPORT_DIAG_PREVIOUS = os.path.join(_EXPORT_DIAG_DIR, 'a9_server_previous_diagnostics.txt')
try:
    if os.path.isfile(_EXPORT_DIAG_PATH) and os.path.getsize(_EXPORT_DIAG_PATH):
        shutil.copyfile(_EXPORT_DIAG_PATH, _EXPORT_DIAG_PREVIOUS)
except (OSError, PermissionError):
    pass
_EXPORT_DIAGF = None
try:
    _EXPORT_DIAGF = open(_EXPORT_DIAG_PATH, 'w', encoding='utf-8', buffering=1)
except (OSError, PermissionError):
    _EXPORT_DIAGF = None
# Keep the Journal view focused on the current session; archive the old view instead of
# letting months of heartbeat traffic keep moving the scroll position after app updates.
try:
    if os.path.isfile(_LOG_PATH) and os.path.getsize(_LOG_PATH):
        _archive_path = os.path.join(LOG_DIR, 'server_previous.log')
        with open(_LOG_PATH, 'rb') as _old, open(_archive_path, 'ab') as _archive:
            shutil.copyfileobj(_old, _archive)
except (OSError, PermissionError):
    pass
_logf = open(_LOG_PATH, 'w', encoding='utf-8', buffering=1)
_full_logf = open(_FULL_LOG_PATH, 'a', encoding='utf-8', buffering=1)
# Android's external-files sandbox is user-reachable through Android/data.
_external_logf = None
_external_full_logf = None
try:
    _external_log_dir = '/storage/emulated/0/Android/data/local.a9emu.server/files/a9emu/logs'
    os.makedirs(_external_log_dir, exist_ok=True)
    _external_logf = open(os.path.join(_external_log_dir, 'customization_diag.log'), 'a', encoding='utf-8', buffering=1)
    _external_full_logf = open(os.path.join(_external_log_dir, 'server_full.log'), 'a', encoding='utf-8', buffering=1)
except (OSError, PermissionError):
    _external_logf = None
    _external_full_logf = None


def log(*a):
    line = time.strftime('%H:%M:%S ') + ' '.join(str(x) for x in a)
    print(line, flush=True)
    _logf.write(line + '\n')
    _full_logf.write(line + '\n')
    if _EXPORT_DIAGF is not None:
        try:
            _EXPORT_DIAGF.write(line + '\n')
        except (OSError, ValueError):
            pass
    if _external_full_logf is not None:
        try:
            _external_full_logf.write(line + '\n')
        except (OSError, ValueError):
            pass
    if _external_logf is not None and ('CUSTOMIZATION' in line or 'customization catalogue' in line):
        try:
            _external_logf.write(line + '\n')
        except (OSError, ValueError):
            pass


def _log_file_only(*a):
    # Preserve quiet HTTP traffic in the full diagnostic log, not the live Journal.
    line = time.strftime('%H:%M:%S ') + ' '.join(str(x) for x in a)
    _full_logf.write(line + '\n')
    if _EXPORT_DIAGF is not None:
        try:
            _EXPORT_DIAGF.write(line + '\n')
        except (OSError, ValueError):
            pass
    if _external_full_logf is not None:
        try:
            _external_full_logf.write(line + '\n')
        except (OSError, ValueError):
            pass


class Request:
    def __init__(self, method, target, headers, body, peer, port):
        self.method = method
        self.target = target
        u = urllib.parse.urlsplit(target)
        self.path = urllib.parse.unquote(u.path)
        self.raw_path = u.path          # still percent-encoded: a path parameter may contain %2F
        self.query = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
        self.headers = headers
        self.body = body
        self.peer = peer
        self.port = port
        self.params = {}

    @property
    def host(self):
        return self.headers.get('host', '127.0.0.1')

    def form(self):
        try:
            return dict(urllib.parse.parse_qsl(self.body.decode('utf-8', 'replace'), keep_blank_values=True))
        except Exception:
            return {}

    def json(self):
        try:
            return json.loads(self.body.decode('utf-8'))
        except Exception:
            return None


class Response:
    def __init__(self, status=200, body=b'', ctype='application/json', headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, separators=(',', ':')).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.status = status
        self.body = body
        self.headers = {'Content-Type': ctype}
        if headers:
            self.headers.update(headers)


REASONS = {200: 'OK', 201: 'Created', 202: 'Accepted', 204: 'No Content', 304: 'Not Modified', 400: 'Bad Request',
           401: 'Unauthorized', 403: 'Forbidden', 404: 'Not Found', 409: 'Conflict', 500: 'Internal Server Error',
           101: 'Switching Protocols'}


class WebSocket:
    def __init__(self, reader, writer, req):
        self.r, self.w, self.req = reader, writer, req
        self.closed = False

    async def recv(self):
        """returns (opcode, payload) for complete messages; None on close"""
        buf = b''; op0 = None
        while True:
            try:
                h = await self.r.readexactly(2)
            except (asyncio.IncompleteReadError, ConnectionError):
                self.closed = True
                return None
            fin = h[0] & 0x80; op = h[0] & 0x0f
            masked = h[1] & 0x80; ln = h[1] & 0x7f
            if ln == 126:
                ln = struct.unpack('>H', await self.r.readexactly(2))[0]
            elif ln == 127:
                ln = struct.unpack('>Q', await self.r.readexactly(8))[0]
            mask = await self.r.readexactly(4) if masked else None
            data = await self.r.readexactly(ln)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if op == 8:
                self.closed = True
                try:
                    await self.send(data[:2], 8)
                except Exception:
                    pass
                return None
            if op == 9:
                await self.send(data, 10); continue
            if op == 10:
                continue
            if op != 0:
                op0 = op
            buf += data
            if fin:
                return op0, buf

    async def send(self, data, opcode=2):
        if isinstance(data, str):
            data = data.encode(); opcode = 1 if opcode == 2 else opcode
        h = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            h += bytes([n])
        elif n < 65536:
            h += bytes([126]) + struct.pack('>H', n)
        else:
            h += bytes([127]) + struct.pack('>Q', n)
        self.w.write(h + data)
        await self.w.drain()


class Server:
    def __init__(self):
        self.routes = []      # (method, [segments], handler)
        self.ws_handler = None
        self.fallback = None

    def route(self, method, pattern):
        segs = [s for s in pattern.split('/') if s]

        def deco(fn):
            self.routes.append((method, segs, fn))
            return fn
        return deco

    def match(self, req):
        parts = [urllib.parse.unquote(s) for s in req.raw_path.split('/') if s]
        for method, segs, fn in self.routes:
            if method != '*' and method != req.method:
                continue
            params = {}
            ok = True
            if segs and segs[-1] == '**':
                if len(parts) < len(segs) - 1:
                    continue
                params['rest'] = '/'.join(parts[len(segs) - 1:])
                cmp_segs, cmp_parts = segs[:-1], parts[:len(segs) - 1]
            else:
                if len(segs) != len(parts):
                    continue
                cmp_segs, cmp_parts = segs, parts
            for s, p in zip(cmp_segs, cmp_parts):
                if s.startswith('{'):
                    params[s[1:-1]] = p
                elif s != p:
                    ok = False; break
            if ok:
                req.params = params
                return fn
        return None

    async def handle(self, reader, writer, port):
        peer = writer.get_extra_info('peername')
        try:
            while True:
                try:
                    head = await reader.readuntil(b'\r\n\r\n')
                except (asyncio.IncompleteReadError, ConnectionError):
                    break
                except asyncio.LimitOverrunError:
                    break
                lines = head.decode('latin1').split('\r\n')
                try:
                    method, target, _ = lines[0].split(' ', 2)
                except ValueError:
                    log('BAD REQUEST LINE', repr(head[:200])); break
                headers = {}
                for l in lines[1:]:
                    if ':' in l:
                        k, v = l.split(':', 1)
                        headers[k.strip().lower()] = v.strip()
                body = b''
                if 'content-length' in headers:
                    body = await reader.readexactly(int(headers['content-length']))
                elif headers.get('transfer-encoding', '').lower() == 'chunked':
                    while True:
                        sz = int((await reader.readline()).strip().split(b';')[0] or b'0', 16)
                        if sz == 0:
                            await reader.readline(); break
                        body += await reader.readexactly(sz)
                        await reader.readline()
                if headers.get('content-encoding') == 'gzip':
                    try:
                        body = gzip.decompress(body)
                    except Exception:
                        pass
                req = Request(method, target, headers, body, peer, port)
                _quiet_request = ((method == 'POST' and req.path == '/connectionstatus') or
                                  (method == 'GET' and req.path.startswith('/v1/assets/') and req.path.endswith('/game_object')))
                _request_log = '>>> [%d] %s %s' % (port, method, target)
                (_log_file_only if _quiet_request else log)(_request_log)
                if not _quiet_request:
                    for k, v in headers.items():
                        log('      %s: %s' % (k, v))
                    if body:
                        log('      body(%d): %s' % (len(body), self.show(body)))
                if headers.get('upgrade', '').lower() == 'websocket':
                    key = headers.get('sec-websocket-key', '')
                    acc = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
                    extra = ''
                    if 'sec-websocket-protocol' in headers:
                        extra = 'Sec-WebSocket-Protocol: %s\r\n' % headers['sec-websocket-protocol'].split(',')[0].strip()
                    writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                                  'Sec-WebSocket-Accept: %s\r\n%s\r\n' % (acc, extra)).encode())
                    await writer.drain()
                    ws = WebSocket(reader, writer, req)
                    log('<<< 101 websocket')
                    if self.ws_handler:
                        await self.ws_handler(ws)
                    break
                fn = self.match(req)
                try:
                    if fn:
                        resp = fn(req)
                        if asyncio.iscoroutine(resp):
                            resp = await resp
                    elif self.fallback:
                        resp = self.fallback(req)
                    else:
                        resp = Response(404, {'error': 'not found'})
                    if not isinstance(resp, Response):
                        resp = Response(200, resp)
                except Exception:
                    log('HANDLER ERROR', traceback.format_exc())
                    resp = Response(500, {'error': 'internal'})
                hdr = 'HTTP/1.1 %d %s\r\n' % (resp.status, REASONS.get(resp.status, 'OK'))
                resp.headers['Content-Length'] = str(len(resp.body))
                resp.headers.setdefault('Connection', 'keep-alive')
                resp.headers.setdefault('Date', time.strftime('%a, %d %b %Y %H:%M:%S GMT', time.gmtime()))
                for k, v in resp.headers.items():
                    hdr += '%s: %s\r\n' % (k, v)
                writer.write(hdr.encode() + b'\r\n' + (resp.body if method != 'HEAD' else b''))
                await writer.drain()
                _response_log = '<<< %d %s%s %s' % (resp.status, '' if fn else '(UNHANDLED) ', resp.headers.get('Content-Type'), self.show(resp.body))
                (_log_file_only if _quiet_request else log)(_response_log)
                if headers.get('connection', '').lower() == 'close':
                    break
        except Exception:
            log('CONN ERROR', traceback.format_exc())
        finally:
            # Close every client connection fully.  Android may stop/restart the local server
            # while the game is leaving; awaiting wait_closed avoids stale transports/sockets.
            try:
                writer.close()
            except Exception:
                pass
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=1.5)
            except (OSError, asyncio.TimeoutError, RuntimeError):
                pass

    @staticmethod
    def show(b, limit=1500):
        try:
            s = b.decode('utf-8')
            if all(c.isprintable() or c in '\r\n\t' for c in s):
                return s[:limit] + ('…(%d)' % len(s) if len(s) > limit else '')
        except Exception:
            pass
        return 'hex:' + b[:400].hex() + ('…(%d)' % len(b) if len(b) > 400 else '')

    async def serve(self, host, ports, ssl_ctx=None, ssl_ports=()):
        servers = []
        for p in ports:
            servers.append(await asyncio.start_server(lambda r, w, p=p: self.handle(r, w, p), host, p, limit=1 << 22))
            log('listening http on %s:%d' % (host, p))
        for p in ssl_ports:
            servers.append(await asyncio.start_server(lambda r, w, p=p: self.handle(r, w, p), host, p, ssl=ssl_ctx, limit=1 << 22))
            log('listening https on %s:%d' % (host, p))
        try:
            await asyncio.gather(*(s.serve_forever() for s in servers))
        finally:
            # serve_forever() is cancelled by server shutdown. Close listeners and wait
            # for their sockets to be released before allowing the event loop to exit.
            for server in servers:
                server.close()
            if servers:
                try:
                    await asyncio.gather(*(server.wait_closed() for server in servers),
                                         return_exceptions=True)
                except (asyncio.CancelledError, RuntimeError):
                    pass
