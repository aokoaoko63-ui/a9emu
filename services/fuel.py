"""Anubis controller + "fuel" business-logic connection (raw TCP).

Phase 1 (DelimitedMsgConnection): JSON messages terminated by CRLF.
    S: {"action":"create connection","success":"true","nonce":...}
    C: {"action":"connect game","room_id":...,"access_token":<token encrypted through janus with the nonce>}
    S: {"action":"connect game","success":true,"slot":"0"}
Phase 2 (hand-off, BinaryMsgConnection): frames  [u32 BE: type << 28 | length][payload]
    type 0x0 Normal, 0x1 Normal (LZ4), 0xF KeepaliveMsg, 0xE KeepaliveRsp
    payload is ChaCha20 encrypted; one continuous stream per direction,
    key/iv = EVP_BytesToKey(sha256, salt="client\\0\\0" (c->s) / "server\\0\\0" (s->c), data=room_id+slot, count=1)
"""
import asyncio, json, os, base64, struct, importlib, sys
import core
from core import log, app
import chacha

MSG_NORMAL, MSG_COMPRESSED, MSG_KEEPALIVE_RSP, MSG_KEEPALIVE = 0x0, 0x1, 0xE, 0xF


class BinaryConn:
    def __init__(self, reader, writer, secret: bytes, pending=b''):
        self.r, self.w = reader, writer
        k, iv = chacha.bytes_to_key(secret, b'client\0\0'); self.rx = chacha.new_cipher(k, iv)
        k, iv = chacha.bytes_to_key(secret, b'server\0\0'); self.tx = chacha.new_cipher(k, iv)
        self.buf = pending
        self.token = None

    async def _read(self, n):
        while len(self.buf) < n:
            d = await self.r.read(65536)
            if not d:
                raise ConnectionError('closed')
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    async def recv(self):
        h = await self._read(4)
        v = int.from_bytes(h, 'big'); typ = v >> 28; ln = v & 0x0FFFFFFF
        return typ, self.rx.crypt(await self._read(ln))

    async def send(self, payload: bytes, typ=MSG_NORMAL):
        self.w.write(((typ << 28) | len(payload)).to_bytes(4, 'big') + self.tx.crypt(payload))
        await self.w.drain()


async def controller(reader, writer):
    buf = b''

    async def send(obj):
        data = json.dumps(obj, separators=(',', ':')).encode()
        log('CTRL >>', data.decode())
        writer.write(data + b'\r\n')
        await writer.drain()

    async def recv_json():
        nonlocal buf
        while b'\n' not in buf:
            d = await reader.read(65536)
            if not d:
                return None
            buf += d
        line, buf = buf.split(b'\n', 1)
        log('CTRL <<', app.show(line.strip()))
        try:
            return json.loads(line.decode())
        except ValueError:
            return {}

    nonce = base64.b64encode(os.urandom(16)).decode()
    await send({'action': 'create connection', 'success': 'true', 'code': '0', 'nonce': nonce})
    room_id = token = None
    slot = '0'
    while True:
        msg = await recv_json()
        if msg is None:
            return
        act = msg.get('action')
        if act == 'connect game':
            room_id = msg.get('room_id', ''); token = msg.get('access_token', '')
            await send({'action': 'connect game', 'success': True, 'code': '0', 'slot': slot})
            break
        log('CTRL unknown action', act)

    conn = BinaryConn(reader, writer, (room_id + slot).encode(), buf)
    conn.token = token
    # Reuse one protocol module across reconnects.
    business = importlib.import_module('business')
    session = business.Session(conn)
    try:
        while True:
            typ, payload = await conn.recv()
            if typ == MSG_KEEPALIVE:
                await conn.send(payload, MSG_KEEPALIVE_RSP)
            elif typ == MSG_KEEPALIVE_RSP:
                pass
            elif typ == MSG_NORMAL:
                await session.on_message(payload)
            else:
                log('BIN unknown frame type 0x%02x len %d' % (typ, len(payload)))
    except (ConnectionError, asyncio.IncompleteReadError) as exc:
        # A game closing its local socket is a normal session end, not a server fault.
        log('business connection ended: %s' % (exc or 'client disconnected'))
    except asyncio.CancelledError:
        # Server shutdown must still propagate cancellation to the entry-point task.
        raise
    finally:
        # Actions are already saved by Session.on_action. A final save is a safety
        # net for login-time repairs and any future handler that changes state.
        try:
            if getattr(session, 'save_path', None) and getattr(session, 'state', None) is not None:
                session.save()
                log('business session closed; profile state flushed')
            else:
                log('business session closed before login; final profile save skipped')
        except Exception as exc:
            log('business session final save failed: %r' % (exc,))


core.tcp_handlers['controller'] = controller
