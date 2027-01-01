# Blazeio.Modules.server_tools
from ..Dependencies import *
from ..Dependencies.alts import *
from .request import *
from .streaming import *

class Simpleserve:
    __slots__ = ('headers','cache_control','CHUNK_SIZE','r','file_size','filename','file_stats','last_modified','etag','last_modified_str','file','content_type','content_disposition','start','end','range_','status', 'exclude_headers', 'inline', 'attachment')
    mimetypes_add_type('image/webp', '.webp')
    compressable = ("text/html","text/css","text/javascript","text/x-python","application/javascript","application/json")
    headers_demux = ddict(content_type = "Content-Type", content_length = "Content-Length", content_disposition = "Content-Disposition", last_modified_str = "Last-Modified", etag = "Etag")
    rare_validation = ("image", "video",)
    def __init__(app, r = None, file: str = "", CHUNK_SIZE: int = 1024, headers: dict = {"Accept-ranges": "bytes"}, cache_control = {"max-age": "3600"}, status: int = 0, exclude_headers: tuple = (), inline: bool = 0, attachment: bool = 0, **kwargs):
        if r and file:
            app.r, app.file, app.CHUNK_SIZE, app.headers, app.cache_control, app.status, app.exclude_headers, app.inline, app.attachment = r, file, CHUNK_SIZE, dict(headers), cache_control, status, exclude_headers, inline, attachment
            if not path.exists(app.file): raise NotFoundErr("Not Found", 404)

    def initialize(app, *args, **kwargs):
        if args or kwargs: app.__init__(*args, **kwargs)

        return app.prepare_metadata()
    
    def is_modified(app):
        if not (if_modified_since := app.r.headers.get("If-modified-since")): return NotImplemented

        if strptime(if_modified_since, "%a, %d %b %Y %H:%M:%S GMT") == strptime(app.last_modified_str, "%a, %d %b %Y %H:%M:%S GMT"):
            raise Abort("", 304, app.headers)
    
    def is_match(app):
        if not (etag := app.r.headers.get("If-none-match")): return

        if etag == app.etag:
            raise Abort("", 304, app.headers)

    def validate_cache(app):
        if app.is_modified() is NotImplemented:
            app.is_match()

    def validate_method(app):
        ...

    def __await__(app):
        yield from app.prepare_metadata().__await__()
        return app

    def __aiter__(app):
        return app.pull()
    
    def handle_range_old(app):
        if (range_ := app.r.headers.get('Range')) and (idx := range_.rfind('=')) != -1:
            app.range_ = range_
            br = range_[idx + 1:]
            _ = br.find("-")
            start, end = br[:_], br[_ + 1:]
            app.start, app.end = int(start), int(end) if end else app.file_size

            if (app.end - app.start) > 1:
                app.end -= 1

            if not (app.end - app.start) or app.end > app.file_size:
                raise Abort("Range Not Satisfiable", 416, {"Content-Range": "bytes */%d" % app.file_size, "Content-Type": app.content_type})

            app.headers["Content-Range"] = "bytes %s-%s/%s" % (app.start, app.end, app.file_size)
            if not app.status: app.status = 206
        else:
            app.start, app.end, app.range_ = 0, app.file_size, range_
            if not app.status: app.status = 200
    
    def handle_range(app):
        if (range_ := app.r.headers.get('Range')) and (idx := range_.rfind('=')) != -1:
            app.range_ = range_
            spec = range_[idx + 1:].strip()
        
            try:
                if spec.startswith("-"):
                    n = int(spec[1:])
                    if n <= 0:
                        raise ValueError
                    app.start = max(app.file_size - n, 0)
                    app.end   = app.file_size - 1
                else:
                    start_s, _, end_s = spec.partition("-")
                    app.start = int(start_s)
                    app.end   = int(end_s) if end_s else app.file_size - 1
            except ValueError:
                raise Abort("Range Not Satisfiable", 416, {"Content-Range": "bytes */%d" % app.file_size, "Content-Type": app.content_type})
        
            if app.start > app.end or app.start >= app.file_size or app.end < 0:
                raise Abort("Range Not Satisfiable", 416, {"Content-Range": "bytes */%d" % app.file_size, "Content-Type": app.content_type})
        
            app.end = min(app.end, app.file_size - 1)

            app.headers["Content-Range"] = "bytes %s-%s/%s" % (app.start, app.end, app.file_size)

            if not app.status:
                app.status = 206
        else:
            app.start, app.end, app.range_ = 0, app.file_size - 1, range_
            if not app.status:
                app.status = 200

    def prepare_metadata(app):
        if not hasattr(app, "file_size"):
            app.file_size = path.getsize(app.file)

        if not hasattr(app, "filename"):
            app.filename = path.basename(app.file)

        app.file_stats = stat(app.file)

        app.last_modified = app.file_stats.st_mtime

        if not hasattr(app, "etag"):
            app.etag = "BlazeIO--%s--%s" % (app.filename, app.file_size)

        app.last_modified_str = strftime("%a, %d %b %Y %H:%M:%S GMT", gmtime(app.last_modified))

        app.content_type = guess_type(app.file)[0]

        if not app.content_type:
            app.content_type = "application/octet-stream"
            app.attachment = 1

        if app.attachment:
            app.content_disposition = 'attachment; filename="%s"' % app.filename
        else:
            app.content_disposition = 'inline; filename="%s"' % app.filename

        for i in app.headers_demux:
            if app.headers_demux[i] not in app.exclude_headers and i in app.__slots__:
                if (val := getattr(app, i, None)):
                    app.headers[app.headers_demux[i]] = val

        if app.cache_control:
            if not (i := "Cache-control") in app.exclude_headers:
                app.headers[i] = "public, max-age=%s, must-revalidate" % (app.cache_control.get("max-age", "3600") if app.content_type[:app.content_type.find("/")] not in app.rare_validation else "3600")
        
        app.handle_range()

        if not app.headers_demux.content_length in app.exclude_headers:
            app.headers[app.headers_demux.content_length] = str(app.end - app.start + (1 if app.status == 206 else 0))

        if app.validate_cache(): return True
        
        app.validate_method()
        return AsyncSyncCompatibilityInstance

    @classmethod
    async def push(cls, *args, **kwargs):
        app = cls()
        await app.initialize(*args, **kwargs)

        if kwargs.get("encode", None) and app.content_type in app.compressable:
            if (encoding := app.r.headers.get("Accept-encoding")):
                for encoder in ("gzip", "br"):
                    if encoder in encoding:
                        app.headers["Content-encoding"] = encoder
                        break

        await app.r.prepare(app.headers, app.status)

        async for chunk in app.pull(): await app.r.write(chunk)

    async def pull(app):
        async with async_open(app.file, "rb") as fd:
            if app.start: fd.seek(app.start)
            while (chunk := await fd.read(app.CHUNK_SIZE)):
                yield chunk
    
                if app.start >= app.end: break
                app.start += len(chunk)
                fd.seek(app.start)

    async def aread(app, size: int):
        async with async_open(app.file, "rb") as fd:
            if app.start: fd.seek(app.start)
            chunk = await fd.read(size)
            app.start += len(chunk)
            return chunk

    async def __aenter__(app):
        app.prepare_metadata()
        return app

    async def __aexit__(app, ext_t, ext_v, tb):
        return False

class HtmlTemplate:
    __slots__ = ()
    html_template_scheme = ddict(
        structure = ("head", "bof", "footer", "eof"),
        max_length = 1,
        scheme = {
            "/": ddict(
                structure = ("head", "bof", "footer", "eof")
            )
        }
    )
    def html_template_validate(app):
        for root, template in app.html_template.items():
            if len(root) > app.html_template_scheme.max_length:
                app.html_template_scheme.max_length = len(root)

            if not (structure := template.get("structure")):
                raise Err("*html_template(template)* must have a *structure*")

            for key in app.html_template_scheme.structure:
                if not structure.get(key):
                    raise Err("*[%s]html_template(template.structure)* must have the *%s* attribute" % (root, key))
    
    def match_template(app, ref: str):
        if len(ref) > app.html_template_scheme.max_length:
            ref = ref[:app.html_template_scheme.max_length]

        while (idx := ref.rfind("/")) != -1:
            if (template := app.html_template.get(ref[:idx+1])):
                return template
            ref = ref[:idx]

    async def send_file(app, r: BlazeioProtocol, file_path: str):
        async with async_open(file_path, "rb") as f:
            while (chunk := await f.read(app.chunk_size)):
                await r.write(chunk)

    async def html_template_handler(app, r: BlazeioProtocol, file_path: str, template: dict):
        async with Simpleserve(r, file_path, app.chunk_size, cache_control = app.cache_control) as f:
            if f.headers.get(f.headers_demux.content_length):
                f.headers[f.headers_demux.content_length] = str(int(f.headers[f.headers_demux.content_length]) + sum([path.getsize(template["structure"][i]) for i in app.html_template_scheme.structure]))

            await r.prepare(f.headers, f.status)
            
            await app.send_file(r, template["structure"][app.html_template_scheme.structure[0]])
            await app.send_file(r, template["structure"][app.html_template_scheme.structure[1]])

            async for chunk in f:
                await r.write(chunk)
                
            await app.send_file(r, template["structure"][app.html_template_scheme.structure[2]])

            await app.send_file(r, template["structure"][app.html_template_scheme.structure[3]])

class StaticServer(HtmlTemplate):
    __slots__ = ("root", "root_dir", "chunk_size", "page_dir", "home_page", "cache_control", "html_template")
    ext_delimiter: str = "."
    html_ext: str = ".html"
    pop_chunked_headers = ("Content-Length", "Content-Range")

    def __init__(app, root: str, root_dir: str, chunk_size: int, page_dir: str = "page", home_page: str = "index.html", cache_control: dict = {"max-age": "3600"}, html_template: (dict, None) = None):
        app.root, app.root_dir, app.chunk_size, app.page_dir, app.home_page, app.cache_control, app.html_template = root, root_dir, chunk_size, page_dir, home_page, cache_control, html_template
        app.validate()
    
    def validate(app):
        if app.html_template:
            app.html_template_validate()
    
    def path_if_exists(app, file_path: str):
        return file_path if path.exists(file_path) else None
    
    def resolve_path(app, r: BlazeioProtocol):
        if path.exists(file_path := (app.path_if_exists(path.join(app.root_dir, route)) or path.join(app.root_dir, app.page_dir, route)) if app.ext_delimiter in (route := r.path[1:] or path.join(app.page_dir, app.home_page)) else path.join(app.root_dir, app.page_dir, route + app.html_ext)):
            return file_path
    
    async def handler(app, r: BlazeioProtocol, file_path: (str, None) = None):
        if r.path[:len(app.root)] != app.root: return

        if not file_path and not (file_path := app.resolve_path(r)):
            raise Abort("Not found", 404)

        if not path.abspath(file_path).startswith(path.abspath(app.root_dir)):
            raise io.Abort("Access denied", 403)

        if file_path.endswith(app.html_ext) and app.html_template and (template := app.html_template.get(r.path) or app.match_template(r.path)):
            return await app.html_template_handler(r, file_path, template)

        async with Simpleserve(r, file_path, app.chunk_size, cache_control = app.cache_control) as f:
            await r.prepare(f.headers, f.status)
            async for chunk in f:
                await r.write(chunk)

    def handle_all_middleware(app, r: BlazeioProtocol):
        return app.handler(r)

if __name__ == "__main__": ...