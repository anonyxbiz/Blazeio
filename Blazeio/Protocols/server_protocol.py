from ..Dependencies.alts import *
from .server_protocol_extratools import *

class BlazeioPayloadUtils:
    __slots__ = ()
    async def transporter(app):
        try:
            await app.on_client_connected(app)
        finally:
            app.close()

    def control(app, duration=0):
        return sleep(duration)

    def close(app):
        app.transport.close()

class BlazeioServerProtocol(BlazeioProtocol, BufferedProtocol, BlazeioPayloadUtils, ExtraToolset):
    __slots__ = ('on_client_connected','__stream__','__is_buffer_over_high_watermark__','__is_at_eof__','__is_alive__','__is_idle__','transport','method','tail','path','headers','__is_prepared__','__status__','content_length','current_length','__perf_counter__','ip_host','ip_port','identifier','__prepared_headers__','__miscellaneous__','__timeout__','__buff__','__buff__memory__','store','transfer_encoding','pull','write','encoder','encoder_obj','__evt__','__overflow_evt__','cancel', 'cancel_on_disconnect',)
    non_bodied_methods = ("GET", "HEAD", "OPTIONS", "DELETE")
    no_response_body_methods = ("HEAD",)
    def __init__(app, on_client_connected, evloop, INBOUND_CHUNK_SIZE=None):
        app.on_client_connected = on_client_connected
        app.__buff__ = bytearray(INBOUND_CHUNK_SIZE)
        app.__stream__ = deque()
        app.__buff__memory__ = memoryview(app.__buff__)
        app.cancel_on_disconnect = True
        app.__is_buffer_over_high_watermark__ = False
        app.__is_at_eof__ = False
        app.__is_alive__ = True
        app.__is_idle__ = False
        app.method = None
        app.tail = "handle_all_middleware"
        app.path = "handle_all_middleware"
        app.headers = None
        app.__is_prepared__ = False
        app.__status__ = 0
        app.content_length = None
        app.transfer_encoding = None
        app.current_length = 0
        app.__prepared_headers__ = None
        app.pull = None
        app.__miscellaneous__ = None
        app.store = None
        app.__timeout__ = None
        app.__evt__ = SharpEvent(evloop = evloop)
        app.__overflow_evt__ = SharpEvent(evloop = evloop)
        app.__initialize__()

    def connection_made(app, transport):
        transport.pause_reading()
        app.transport = transport
        app.cancel = (task := loop.create_task(app.transporter())).cancel
        task.__BlazeioProtocol__ = app

    def abort_connection(app):
        if app.cancel and app.cancel_on_disconnect:
            app.cancel()
        raise ClientDisconnected(origin = "abort_connection")

    def state(app, truncante: bool = False):
        s = ddict({key: str(value)[:500] if truncante and not isinstance(value, (int, str)) else value for key in app.__class__.__slots__ if (value := getattr(app, key, "")) or 1})
        
        if isinstance(store := s.get("store"), dict):
            s.update(store)

        return s

    def request(app, *args, **kwargs):
        return app.__aiter__(*args, **kwargs)

    async def writer(app, data: (bytes, bytearray)):
        if not app.__is_prepared__:
            app.__is_prepared__ = True
        await app.buffer_overflow_manager()

        if not app.transport.is_closing():
            app.transport.write(data)
        else:
            app.abort_connection()

class Httpkeepalive:
    __slots__ = ("web", "after_middleware", "__default_handler__", "timeout", "_max", "idle_timeout", "daemon_interval", "keepalive_headers", "event",)
    def __init__(app, web: (None, Utype,), after_middleware: (None, Utype) = None, __default_handler__: (None, Utype) = None, timeout: (int, Utype) = 60*5, _max: (int, Utype) = 1000**2, idle_timeout: (int, Utype) = 20, daemon_interval: (int, Utype) = 30):
        set_from_args(app, locals(), Utype)
        app.event = SharpEvent()
        if not app.after_middleware:
            if (after_middleware := app.web.declared_routes.pop("after_middleware", None)):
                app.after_middleware = after_middleware.get("func")
        app.configure()

    def configure(app):
        if app.web.__main_handler__ is not NotImplemented:
            app.__default_handler__ = app.web.__main_handler__

        app.keepalive_headers = (
            b"Connection: Keep-Alive\r\n"
            b"Keep-Alive: timeout=%d, max=%d\r\n" % (app.timeout, app._max)
        )
        # app.web.create_task_on_start(app.keepalive_daemon())

    def get_handler(app):
        return app.__default_handler__ or app.web.__default_handler__

    async def timeout_daemon(app):
        while 1:
            await sleep(app.daemon_interval)
            for r in [task.__BlazeioProtocol__ for task in all_tasks(loop = ioConf.loop) if hasattr(task, "__BlazeioProtocol__") and hasattr(task.__BlazeioProtocol__, "__perf_counter__") and (perf_counter() - task.__BlazeioProtocol__.__perf_counter__) >= (task.__BlazeioProtocol__.__timeout__ or app.timeout)]:
                r.cancel()

    async def keepalive_daemon(app):
        while 1:
            await sleep(app.idle_timeout)
            await app.event.wait_clear()

            for r in [task.__BlazeioProtocol__ for task in all_tasks(loop = ioConf.loop) if hasattr(task, "__BlazeioProtocol__") and hasattr(task.__BlazeioProtocol__, "__is_idle__")]:
                r.transport.resume_reading()

    async def ensure_ready(app, r):
        try:
            r.__is_idle__ = True
            r.transport.resume_reading()
            await r.ensure_reading()
        finally:
            r.__is_idle__ = False

        return r

    async def __main_handler__(app, r):
        while not r.transport.is_closing():
            exc = None
            try:
                app.event.set()
                r += app.keepalive_headers
                await app.get_handler()(r)
            except Abort as e:
                await e.text(r)
            except (Eof, ServerGotInTrouble, BrokenPipeError):
                ...
            except (CancelledError, KeyboardInterrupt, CloseConnection, ClientDisconnected, ServerDisconnected):
                raise
            except Exception as e:
                exc = e
            finally:
                if r.__is_prepared__:
                    if r.__status__:
                        await r.eof()
                else:
                    await Abort("Server Got In Trouble", 500).text(r)

                if app.after_middleware: await app.after_middleware(r)

                if exc:
                    await traceback_logger(exc, frame = 4)

                ServerProtocolEssentials.reset(r)
                await app.ensure_ready(r)

class ConnectionTaskShield:
    __slots__ = ("r", "cancel_on_disconnect",)
    def __init__(app, r: BlazeioProtocol = None):
        app.r = r or current_task().__BlazeioProtocol__
        app.cancel_on_disconnect = app.r.cancel_on_disconnect

    async def __aenter__(app):
        app.r.cancel_on_disconnect = False
        return app

    async def __aexit__(app, *args):
        app.r.cancel_on_disconnect = app.cancel_on_disconnect
        if app.r.transport.is_closing():
            app.r.abort_connection()

        return False

if __name__ == "__main__": ...