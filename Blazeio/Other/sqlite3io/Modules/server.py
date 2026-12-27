# ./Other/sqlite3io/Modules/server.py
import Blazeio as io

@io.Scope.Sql
class SqlConnectionCursor:
    __slots__ = ("sqlconn", "__conn__", "__cursor__")
    def __init__(app, sqlconn, conn, *args, **kwargs):
        app.sqlconn, app.__conn__, app.__cursor__ = sqlconn, conn, conn.cursor(*args, **kwargs)

    def __getattr__(app, name):
        return getattr(app.__cursor__, name)

    def __enter__(app):
        return app.__cursor__.__enter__()

    def __exit__(app, *exc):
        return app.__cursor__.__exit__(*exc)

    def __iter__(app):
        return app.__cursor__.__iter__()

    async def __aenter__(app):
        return await app.__conn__.__aenter__()

    async def __aexit__(app, *args):
        return await app.__conn__.__aexit__(*args)

    async def execute(app, *args, **kwargs):
        async with app.sqlconn: return await app.sqlconn.loop.run_in_executor(app.sqlconn.executor, app.__cursor__.execute, *args, **kwargs) if io.Scope.Sql.App.use_threads else app.__cursor__.execute(*args, **kwargs)

    async def executemany(app, *args, **kwargs):
        async with app.sqlconn: return await app.sqlconn.loop.run_in_executor(app.sqlconn.executor, app.__cursor__.executemany, *args, **kwargs) if io.Scope.Sql.App.use_threads else app.__cursor__.executemany(*args, **kwargs)

    async def iter_json_rows(app):
        columns = [col[0] for col in app.description]

        try:
            for row in app: yield dict(zip(columns, row))
        except io.Scope.Sql.sqlite3.Error:
            ...

@io.Scope.Sql
class SqlConnection:
    __slots__ = ("args", "kwargs", "db_path", "loop", "executor", "cond", "__perf_counter__", "__conn__", "write_query_daemon_event", "__ttl__", "write_query_daemon_queue", "write_queries_on_connection", "tasks", "event_file")
    def __init__(app, db_path: str, *args, **kwargs):
        app.args, app.kwargs, app.db_path, app.loop, app.executor, app.cond, app.__perf_counter__, app.__ttl__, app.event_file = args, kwargs, db_path, io.ioConf.get_event_loop(), io.Scope.Sql.ThreadPoolExecutor(max_workers=1), io.ioCondition(), io.perf_counter(), kwargs.pop("__ttl__", ((60**2)*24)), "%s.events" % db_path
        app.write_query_daemon_event, app.write_query_daemon_queue, app.write_queries_on_connection = io.SharpEvent(), io.deque(), 0

        app.create_connection()

        app.tasks = [io.create_task(app.write_query_daemon())]
        if app.__ttl__:
            app.tasks.append(io.create_task(app.ttl_daemon()))

    def create_connection(app):
        app.__conn__ = io.Scope.Sql.sqlite3.connect(app.db_path, *app.args, **app.kwargs)
        app.write_queries_on_connection = 0

    async def cursor(app, *args, **kwargs):
        async with app:
            return io.Scope.Sql.SqlConnectionCursor(app, app.__conn__, *args, **kwargs)

    def __getattr__(app, name):
        return getattr(app.__conn__, name)

    def __enter__(app):
        return app.__conn__.__enter__()

    def __exit__(app, *exc):
        return app.__conn__.__exit__(*exc)

    def write_query(app, query: dict):
        app.write_queries_on_connection += 1
        app.write_query_daemon_queue.append(query)
        app.write_query_daemon_event.set()

    async def drain_write_query_queue(app):
        async with io.async_open(app.event_file, "ab") as f:
            while app.write_query_daemon_queue:
                await f.write(b"\n%b" % io.Scope.Sql.App.encryption_client.encrypt(io.dumps(app.write_query_daemon_queue.popleft(), indent=0).encode()))
        
    async def write_query_daemon(app):
        while 1:
            await app.write_query_daemon_event.wait_clear()
            await app.drain_write_query_queue()

    async def daemon(app):
        if not io.path.exists(app.event_file):
            await io.asave(app.event_file, b"", mode = "ab")

        with io.Scope.Sql.Inotify() as inotify:
            inotify.add_watch(app.event_file, io.Scope.Sql.Mask.MODIFY | io.Scope.Sql.Mask.CLOSE_WRITE)

            async for event in inotify:
                if event.path == app.event_file: continue
                
                if app.write_queries_on_connection:
                    app.write_queries_on_connection = 0
                    continue

                await app.aclose(1)
                app.create_connection()

    async def ttl_daemon(app):
        async for i in io.ayield(app.__ttl__):
            if not i or not app.write_queries_on_connection: continue
            await app.aclose()
            app.create_connection()

    async def aclose(app):
        async with app.cond:
            try:
                app.__conn__.commit()
            except io.Scope.Sql.sqlite3.Error as e:
                await io.plog.b_red("sqlite3io", "an error occurred while closing database (%s)..." % app.db_path, e)
            finally:
                app.__conn__.close()

            app.__conn__ = None

    async def __aenter__(app):
        return await app.cond.__aenter__()

    async def __aexit__(app, *args):
        return await app.cond.__aexit__(*args)

    async def acommit(app):
        return app.__conn__.commit()

    async def execute(app, *args, **kwargs):
        async with app: return await app.loop.run_in_executor(app.executor, app.__conn__.execute, *args, **kwargs) if io.Scope.Sql.App.use_threads else app.__conn__.execute(*args, **kwargs)

    async def executemany(app, *args, **kwargs):
        async with app: return await app.loop.run_in_executor(app.executor, app.__conn__.executemany, *args, **kwargs) if io.Scope.Sql.App.use_threads else app.__conn__.executemany(*args, **kwargs)

@io.Scope.Sql.instantiate
class Auth:
    __slots__ = ("routes",)
    def __init__(app):
        app.routes = io.ddict()

    def require(app, route: str):
        def wrapper(fn):
            return fn
        
        app.routes[route] = True

        return wrapper

    async def before_middleware(app, r: io.BlazeioProtocol):
        if r.path not in app.routes: return

        if not (signature_hash := r.headers.get(io.Scope.Sql.App.signature_hash_header)):
            raise io.Abort("signature hash is required but its missing", 401)

        if not io.Scope.Sql.Server.signature_client.verify(signature_hash, str(io.Scope.Sql.Server.signature_client.get_current_timestamp()).encode()):
            raise io.Abort("Signature hash did not match computed hash", 401)

@io.Scope.Sql.instantiate
class Events:
    __slots__ = ("events",)
    def __init__(app):
        app.events = io.ddict()
        app.events.writes = io.SharpEvent()
        io.Scope.Sql.web.attach(app)

    def add_event(app, form: io.ddict, cursor):
        if not int(cursor.rowcount): return
        app.events.writes.set(io.ddict(q = form.q, parameters = form.parameters, changed_rows = cursor.rowcount, lastrowid = cursor.lastrowid))

    @io.Scope.Sql.Auth.require("/events/await")
    async def _events_await(app, r: io.BlazeioProtocol):
        await io.Scope.Sql.Auth.before_middleware(r)
        if not (form := await r.json()).get("q"): raise io.Abort("q is required but its missing", 403)

        async with io.Scope.Sql.ServerParser(r) as parser:
            while 1:
                event = await app.events.writes.wait_clear()

                if not event or not isinstance(event, dict) or not event.q.startswith(form.q): continue

                await parser.write(io.dumps(event, indent=0))

class ScanQueryLogger:
    __slots__ = ("srv", "queue", "event", "cond")
    def __init__(app, srv):
        app.srv, app.queue, app.event, app.cond = srv, io.deque(), io.SharpEvent(), io.ioCondition()
        io.Scope.Sql.web.create_task_on_start(app.daemon())

    def log(app, query):
        app.queue.append(query)
        app.event.set()

    async def drain_queue(app):
        while app.queue:
            query = app.queue.popleft()

            if app.srv.Sql.App.log_read_queries:
                await io.plog.b_yellow("sqlite3io.logger", io.dumps(io.ddict(query = query.args[:2]), indent=0))
    
            if app.srv.Sql.App.log_scan_queries:
                await query.cursor.execute("EXPLAIN QUERY PLAN %s" % query.args[0], *(query.args[1:]))
    
                explain = [i async for i in query.cursor.iter_json_rows()]
    
                if not [detail for i in explain if (detail := i.get("detail")) and detail.startswith("SCAN") and not detail.startswith("SCAN CONSTANT ROW")]: continue
    
                await io.plog.b_red("sqlite3io.logger", io.dumps(io.ddict(query = query.args[:2], explain = explain), indent=0))

    async def daemon(app):
        while 1:
            await app.event.wait_clear()
            await app.drain_queue()

@io.Scope.Sql.instantiate
class Server:
    __slots__ = ("Sql", "conns", "cond", "signature_client", "states", "logger")
    accept_methods: tuple = ("POST", "PUT")
    commit_frequency: int = ((60**2)*24)
    write_queries: tuple = ("INSERT", "UPDATE", "DELETE")
    read_queries: tuple = ("SELECT", "WITH")
    def __init__(app):
        app.Sql = io.Scope.Sql
        app.conns = io.ddict()
        app.states = io.ddict()
        app.logger = ScanQueryLogger(app) if any([app.Sql.App.log_read_queries, app.Sql.App.log_scan_queries]) else None
        app.cond = io.ioCondition()
        app.signature_client = app.Sql.SignatureClient(app.Sql.App.secret_key)
        io.Scope.Sql.web.create_task_on_start(app.commit_daemon())
        io.Scope.Sql.web.on_exit_middleware(app.on_exit)
        io.Scope.Sql.web.attach(app)

    async def commit_conns(app):
        async with app.cond:
            for i in app.conns:
                if not (conn := app.conns.get(i)): continue
                await conn.acommit()

    async def commit_daemon(app):
        async for i in io.ayield(io.Scope.Sql.App.commit_frequency):
            await app.commit_conns()

    async def on_exit(app, conns: list = []):
        async with app.cond:
            for conn in (conns or list(app.conns.values())):
                if not app.conns.pop(conn.db_path, None): continue
                await conn.aclose()

    def mux(app, delimiter, data):
        return b"%b%X%b%b" % (delimiter, len(data), delimiter, data.encode())

    async def get_or_create_conn(app, r: io.BlazeioProtocol, sqlliteio_db_path: str, **kwargs):
        async with app.cond:
            if (conn := app.conns.get(sqlliteio_db_path)):
                return conn

            app.conns[sqlliteio_db_path] = (conn := io.Scope.Sql.SqlConnection(sqlliteio_db_path, check_same_thread = False, **kwargs))

            await conn.execute("PRAGMA journal_mode = WAL;")
            await conn.execute("PRAGMA synchronous = NORMAL;")
            await conn.execute("PRAGMA busy_timeout = 30000;")
            await conn.execute("PRAGMA temp_store = MEMORY;")

            if app.Sql.App.connection_commands:
                for i in app.Sql.App.connection_commands.split(";"):
                    await conn.execute("%s;" % i)

        return conn

    async def get_json(app, r: io.BlazeioProtocol):
        if r.method not in app.accept_methods:
            raise io.Abort("Unacceptable request method", 403)

        if (signature_hash := r.headers.get(app.Sql.App.signature_hash_header, None)) is None: 
            raise io.Abort("signature hash is required but its missing", 401)

        payload = bytearray()

        async for chunk in r.pull():
            payload.extend(chunk)
            if len(payload) >= app.Sql.App.max_request_body_size:
                raise io.Abort("request payload exceeded the set maximum", 403)

        if not app.signature_client.verify(signature_hash, payload):
            raise io.Abort("Signature hash did not match computed hash", 401)

        try:
            if not (form := io.ddict(io.loads(payload.decode("utf-8")))).get("q"):
                raise io.Abort("q is required but its missing", 403)

            elif not isinstance(form.get("parameters"), list):
                raise io.Abort("parameters must be a list", 403)

            query = io.ddict(form = form)

            if not isinstance(ttl := query.form.get("ttl", app.Sql.App.connection_ttl), int):
                raise io.Abort("ttl must be an int", 403)
            else:
                query.ttl = int(ttl)

            if not (sqlliteio_db_path := r.headers.get(app.Sql.App.sqlliteio_db_path_header)):
                raise io.Abort("sqlliteio_db_path header is required but its missing", 401)

            conn = await app.get_or_create_conn(r, sqlliteio_db_path, __ttl__ = query.ttl)

            query.args, query.sqlliteio_db_path, query.conn, query.cursor, query.delimiter = [form.q], sqlliteio_db_path, conn, await conn.cursor(), str(r.headers.get(app.Sql.App.sqlliteio_delimiter_header, "\x15")).encode()

            query.args.append(form.parameters)

            query.executor = query.cursor.executemany if query.form.get("mode") == "executemany" else query.cursor.execute

            if app.Sql.App.read_only:
                if form.q[:form.q.find(" ")].upper() in app.write_queries:
                    raise io.Abort("Cannot perform write queries when the server is read only", 403)

            if app.logger and form.q[:form.q.find(" ")].upper() in app.read_queries:
                app.logger.log(query)

            return query

        except io.JSONDecodeError:
            raise io.Abort("No valid JSON found in the stream.", 403)

    async def _execute(app, r: io.BlazeioProtocol):
        query = await app.get_json(r)

        await r.prepare({"Transfer-encoding": "chunked", "Content-type": "video/mp4", "Cache-Control": "no-store, no-cache, must-revalidate, private", "Cloudflare-CDN-Cache-Control": "no-store, no-cache", "Pragma": "no-cache", "X-Accel-Buffering": "no"}, 200)

        try:
            await query.executor(*tuple(query.args))
        except Exception as e:
            raise io.Eof(await r.write(app.mux(query.delimiter, io.dumps(io.ddict(error = str(e))))))
 
        if not query.cursor.description:
            io.Scope.Sql.Events.add_event(query.form, query.cursor)
            query.conn.write_query(query.form)
            raise io.Eof(await r.write(app.mux(query.delimiter, io.dumps(io.ddict(success = True)))), io.Scope.Sql.Events.add_event(query.form, query.cursor))

        columns = [col[0] for col in query.cursor.description]
        
        try:
            for row in query.cursor:
                await r.write(app.mux(query.delimiter, io.dumps(dict(zip(columns, row)))))
        except io.Scope.Sql.sqlite3.Error:
            ...

if __name__ == "__main__": ...