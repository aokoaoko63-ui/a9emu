"""Asphalt 9: Legends (Steam 4.7.0d, May 2024 build) server emulator - entry point.

    python server.py

Handlers live in services/*.py and are hot-reloaded when a file changes, so the server
can stay up while the protocol is being worked out.
"""
import asyncio, importlib, os, sys, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import app, HOST, PORT, log  # noqa: E402
import services  # noqa: E402

_mtimes = {}


def _scan():
    out = {}
    d = os.path.join(HERE, 'services')
    for fn in os.listdir(d):
        if fn.endswith('.py'):
            out[fn] = os.path.getmtime(os.path.join(d, fn))
    return out


def reload_if_changed():
    global _mtimes
    cur = _scan()
    if cur == _mtimes:
        return
    first = not _mtimes
    _mtimes = cur
    if first:
        return
    log('--- reloading services')
    saved = (list(app.routes), app.ws_handler)
    app.routes.clear()
    try:
        # drop and re-import so that registration order follows services/__init__.py
        for name in [n for n in sys.modules if n == 'services' or n.startswith('services.')]:
            del sys.modules[name]
        importlib.import_module('services')
    except Exception:
        log('RELOAD FAILED\n' + traceback.format_exc())
        app.routes[:] = saved[0]; app.ws_handler = saved[1]


_orig_match = app.match


def match(req):
    reload_if_changed()
    return _orig_match(req)


app.match = match

async def tcp_entry(reader, writer):
    reload_if_changed()
    import core
    fn = core.tcp_handlers.get('controller')
    peer = writer.get_extra_info('peername')
    log('TCP connect from', peer)
    try:
        if fn:
            await fn(reader, writer)
        else:
            while True:
                d = await reader.read(65536)
                if not d:
                    break
                log('TCP <<', app.show(d))
    except Exception:
        log('TCP ERROR\n' + traceback.format_exc())
    finally:
        log('TCP closed', peer)
        try:
            writer.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(writer.wait_closed(), timeout=1.5)
        except (OSError, asyncio.TimeoutError, RuntimeError):
            pass



async def season_rotation_maintenance():
    """Check the device/server UTC clock every 30s; request paths also catch up after sleep."""
    while True:
        try:
            import season_v14
            changed = season_v14.ensure_active_season()
            if changed:
                log('season rotation timer applied new active season')
        except Exception:
            log('SEASON ROTATION TIMER ERROR\n' + traceback.format_exc())
        try:
            await asyncio.sleep(max(5, int(getattr(season_v14, 'ROTATION_INTERVAL_SECONDS', 30))))
        except Exception:
            await asyncio.sleep(30)

async def main():
    import core
    log('A9Server R56 QA bootstrap-fixed Legend Pass rotation runtime starting')
    try:
        import season_v14
        season_v14.ensure_active_season()
        if getattr(season_v14, '_QA_ROTATION_MODE', False):
            log('[QA_ROTATION] TEST BUILD ONLY: each season lasts %ss; production rotation state is isolated' %
                season_v14._rotation_duration_seconds())
        log('[SEASON_ROTATION] startup active name=%s event=%s start=%s end=%s' % (
            season_v14.SEASON_NAME, season_v14.EVENT_ID,
            season_v14._utc_text(season_v14.SEASON_START_TS), season_v14._utc_text(season_v14.SEASON_END_TS)))
    except Exception:
        log('initial season rotation check failed\n' + traceback.format_exc())
    srv = await asyncio.start_server(tcp_entry, HOST, core.CTRL_TCP_PORT)
    log('listening tcp on %s:%d' % (HOST, core.CTRL_TCP_PORT))
    http_task = asyncio.create_task(app.serve(HOST, [PORT]), name='a9-http')
    tcp_task = asyncio.create_task(srv.serve_forever(), name='a9-controller')
    rotation_task = asyncio.create_task(season_rotation_maintenance(), name='season-rotation')
    try:
        await asyncio.gather(http_task, tcp_task, rotation_task)
    finally:
        # Stop both listeners as one unit. This also runs when Android cancels the
        # server task; the next launch can bind to the same local ports cleanly.
        srv.close()
        for task in (http_task, tcp_task, rotation_task):
            if not task.done():
                task.cancel()
        try:
            await asyncio.gather(http_task, tcp_task, return_exceptions=True)
        except (asyncio.CancelledError, RuntimeError):
            pass
        try:
            await srv.wait_closed()
        except (OSError, RuntimeError):
            pass


if __name__ == '__main__':
    reload_if_changed()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
