# ./Other/sqlite3io/Modules/client.py
import Blazeio as io
from .security import SignatureClient
from .protocol import Parser, Sqlite3ioEvent

class StreamTo:
    __slots__ = ("session", "stream", "headers", "status_code")
    def __init__(app, session, stream: io.BlazeioProtocol, headers: dict = {}, status_code: (int, None) = 200):
        app.session, app.stream, app.headers, app.status_code = session, stream, io.ddict(headers), status_code

    def __call__(app, *args, **kwargs):
        return app.stream_into(*args, **kwargs)

    async def stream_into(app, cmd: str, *params, **kwargs):
        app.headers["Content-type"] = "application/json"
        app.headers["Transfer-encoding"] = "chunked"

        if not app.stream.__is_prepared__:
            await app.stream.prepare(app.headers, app.status_code)

        return await app.session.pipe_to(app.stream, cmd, *params, **kwargs)

class Querylize:
    __slots__ = ("included", "queries", "params")
    def __init__(app, included: str = ""):
        app.included, app.queries, app.params = included, [], []

    def add(app, *args):
        app.queries.extend(args)
        return app.add_params

    def add_params(app, *args):
        app.params.extend(args)
        return app

    def query(app):
        return app.included + " AND ".join(app.queries) if app.queries else ""

class Migrators:
    __slots__ = ()
    def prepare_tables(app):
        for name, table in app.schema.get("tables").items():
            if not table.get("sql"):
                table["sql"] = "CREATE TABLE %s (%s%s)" % (name, (", ".join(["%s %s" % (key, value) for key, value in table.get("columns").items()])), ", " + ", ".join(list(table.get("commands"))) if table.get("commands") else "")

    async def checker(app, cmd: str, *args, **kwargs):
        return await app(cmd, *args, **kwargs)

    async def sync_tables(app):
        sqlite_master = [await app("SELECT * FROM sqlite_master WHERE type='table' AND name='%s';" % name) for name, table in app.schema.get("tables").items()]
        return {i.get("name"): i for i in sqlite_master if i}

    async def check_tables(app):
        if (drops := ["DROP TABLE IF EXISTS %s" % name for name, table in app.schema.get("tables").items() if table.get("drop")]):
            await io.gather(*[io.create_task(app.checker(i)) for i in drops])

        if not (results := await app.sync_tables()):
            await io.plog.b_yellow("No tables found!")

        queries, on_creation_queries_batch = [], []

        for name, table in app.schema.get("tables").items():
            if not (result := results.get(name)):
                queries.append(table.get("sql"))
                if (covering_index := table.get("covering_index")):
                    if not isinstance(covering_index, (list,)):
                        covering_index = [covering_index]

                    for i, idx in enumerate(covering_index):
                        queries.append("CREATE INDEX idx_%s_covering%s ON %s (%s)" % (name, ("_%s" % i) if i else "_", name, idx))

                if table.get("create_index"):
                    if (tbl_columns := list(table.get("columns").keys())):
                        queries.extend(["CREATE INDEX IF NOT EXISTS idx_%s_%s ON %s (%s)" % (name, i, name, i) for i in tbl_columns])

                if (on_creation_queries := table.get("on_creation_queries")):
                    on_creation_queries_batch.extend(on_creation_queries) if isinstance(on_creation_queries, list) else on_creation_queries_batch.append(on_creation_queries)

            elif result.get("sql") != table.get("sql"):
                for column, definition in table.get("columns").items():
                    if "%s %s" % (column, definition) not in result.get("sql"):
                        queries.append("ALTER TABLE %s ADD COLUMN %s %s" % (name, column, definition))

        for batch in (queries, on_creation_queries_batch):
            for query in batch:
                if (result := await app(query)):
                    await io.plog.b_green("Executed query...", io.dumps(io.ddict(query = query, result = result)))

class Modules:
    __slots__ = ()
    def querylizer(app, *args, **kwargs):
        return Querylize(*args, **kwargs)

    def stream_to(app, *args, **kwargs):
        return StreamTo(app, *args, **kwargs)

    def events(app, *args, **kwargs):
        return Sqlite3ioEvent(app, *args, **kwargs)

    def idx_gen(app, start: int, end: int = 1000):
        for i in range(1, end):
            for idx in range(start, 1*i):
                yield idx

    async def unique_token(app, q: str, *params, start: int = 1):
        for idx in app.idx_gen(start):
            if not await app(q, *params, token := io.token_urlsafe(idx)[:idx]):
                return token

    async def unique_id(app, q: str, *params, start: int = 1):
        for idx in app.idx_gen(start):
            if not await app(q, *params, token := str(io.uuid4())[:idx]):
                return token

    async def unique_hex(app, q: str, *params, start: int = 1):
        for idx in app.idx_gen(start):
            if not await app(q, *params, token := io.token_hex(idx)[:idx]):
                return token

class SqlSession(Modules, Migrators):
    __slots__ = ("url", "conn", "schema", "secret_key", "sqlliteio_db_path", "schema_file_path", "table_checks_completion_event", "signature_client", "connection_ids", "connection_kwargs")
    max_connection_id = 20
    def __init__(app, url: str, secret_key: str, sqlliteio_db_path: str, schema: dict = {}, initialize: bool = False, schema_file_path: str = "", **connection_kwargs):
        io.set_from_args(app, locals(), (str, dict))
        app.sanitize_url()
        app.signature_client = SignatureClient(app.secret_key)
        app.table_checks_completion_event = io.SharpEvent()
        app.connection_ids = 0
        app.connection_kwargs = connection_kwargs
        
        if app.schema_file_path and io.path.exists(app.schema_file_path):
            app.schema = io.Dotifile(app.schema_file_path)

        if app.schema: app.prepare_tables()
        if initialize: io.create_task(app.initialize())

    def connection_id(app):
        if app.connection_ids >= app.max_connection_id:
            app.connection_ids = 0

        app.connection_ids += 1

        return app.connection_ids

    def sanitize_url(app):
        pointer: int = 0
        if (idx := app.url[pointer:].find("//")) != -1:
            pointer += (idx + 2)

        if (idx := app.url[pointer:].find("/")) == -1: return

        app.url = app.url[:pointer + idx]
    
    def sanitize_value(app, value):
        if value is None:
            value = "NULL"

        elif isinstance(value, bool):
            value = int(value)

        return str(value)

    async def initialize(app):
        if not app.schema: return
        try:
            await app.check_tables()
        finally:
            app.table_checks_completion_event.set()

    def __call__(app, *args, **kwargs):
        return app.json(*args, **kwargs)

    def __await__(app):
        yield from app.table_checks_completion_event.wait().__await__()
        return

    @property
    def __name__(app):
        return "SqlSession"

    @classmethod
    async def query(cls, app, *args, **kwargs):
        return await app.sql(*args, **kwargs)

    def sql(app, *args, **kwargs):
        return app.json(*args, **kwargs)

    async def json(app, *args, data_type = dict, **kwargs):
        data = [i if isinstance(i, dict) else io.ddict(io.loads(i.decode())) async for i in app.execute(*args, **kwargs)]

        return data.pop(0) if len(data) == 1 and data_type != list else data

    async def pipe_json(app, source):
        return [i if isinstance(i, dict) else io.ddict(io.loads(i.decode())) async for i in source]

    async def ajson(app, *args, **kwargs):
        async for row in app.execute(*args, **kwargs):
            yield io.ddict(io.loads(row.decode()))

    async def aenumerate(app, *args, **kwargs):
        row_count = 0
        async for row in app.ajson(*args, **kwargs):
            yield (row_count, row)
            row_count += 1

    async def execute(app, q, *parameters, **kwargs):
        data = io.ddict(q = q, parameters = [], mode = "execute", **kwargs, **app.connection_kwargs)
        for i in parameters:
            data.parameters.append(app.sanitize_value(i))

        payload = io.dumps(data, indent=0).encode()
        signature_hash = app.signature_client.sign(payload)
        sqlite3io_unavailable = False

        try:
            async with io.getSession.post("%s/execute" % app.url, {"Transfer-encoding": "chunked", "X-sqlliteio-hmac-sha256-hash": signature_hash, "X-sqlliteio-db-path": app.sqlliteio_db_path, "Content-type": "application/json"}) as resp:
                await resp.eof(payload)
    
                await resp.prepare_http()
    
                if not resp.ok():
                    raise io.Abort(await resp.text(), resp.status_code)
    
                try:
                    async for chunk in Parser(resp):
                        yield chunk
                except GeneratorExit:
                    return
        except OSError:
            sqlite3io_unavailable = 1

        if sqlite3io_unavailable:
            raise io.ServerDisconnected("The sqlite3io server is unavailable", "Blazeio.Other.sqlite3io.Modules.client::SqlSession.execute")

    async def executemany(app, q, *parameters, **kwargs):
        data = io.ddict(q = q, parameters = [], mode = "executemany", **kwargs)

        for i in parameters:
            if not isinstance(i, (tuple, list)):
                raise io.ModuleError("Blazeio.Other.sqlite3io.Modules.client::SqlSession.executemany", "parameter value must be a tuple or list, got: %s" % io.dumps(io.ddict(value = i, q = q, parameters = parameters)))

            data.parameters.append(tuple([app.sanitize_value(value) for value in i]))

        payload = io.dumps(data, indent=0).encode()
        signature_hash = app.signature_client.sign(payload)
        sqlite3io_unavailable = False
        results = []

        try:
            async with io.getSession.post("%s/execute" % app.url, {"Transfer-encoding": "chunked", "X-sqlliteio-hmac-sha256-hash": signature_hash, "X-sqlliteio-db-path": app.sqlliteio_db_path, "Content-type": "application/json"}) as resp:
                await resp.eof(payload)
    
                await resp.prepare_http()
    
                if not resp.ok():
                    raise io.Abort(await resp.text(), resp.status_code)
    
                try:
                    async for chunk in Parser(resp):
                        results.append(io.ddict(io.loads(chunk.decode())))
                except GeneratorExit:
                    ...
        except OSError:
            sqlite3io_unavailable = 1

        if sqlite3io_unavailable:
            raise io.ServerDisconnected("The sqlite3io server is unavailable", "Blazeio.Other.sqlite3io.Modules.client::SqlSession.execute")

        return results

    async def pipe_to(app, stream, *args, **kwargs):
        row_count = 0
        await stream.write(b"[\n")
        async for row in app.execute(*args, **kwargs):
            if row_count:
                row = b",\n%b" % row

            row_count += 1

            await stream.write(row)
        
        await stream.eof(b"\n]")

        return row_count

if __name__ == "__main__":
    ...