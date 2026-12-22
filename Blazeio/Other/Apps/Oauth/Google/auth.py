# ./Other/Apps/Oauth/Google/auth.py
import Blazeio as io
import Blazeio.Other.Apps.Middleware.request_form as request_form
from .sessions import SessionCache

model = request_form.RequestModel()

class Cookie:
    __slots__ = ("name", "options", "expires_after",)
    logout_set_date: str = "Tue, 07 Jan 2000 01:48:07 UTC"
    pending_session_ttl: int = (60*5)
    def __init__(app, name: str, secure: (bool,) = True, http_only: (bool,) = True, expires_after: int = 1800):
        app.name, app.options, app.expires_after = name, io.ddict(secure = secure, http_only = http_only), expires_after

class Client:
    __slots__ = ("id", "secret", "origin")
    def __init__(app, id: str, secret: str, origin: str):
        io.set_from_args(app, locals(), (str,))

class Session:
    __slots__ = ("cookie", "expires_at", "ip", "ua", "status", "origin", "user")
    def __init__(app, cookie: str, expires_at: str, ip: str, ua: str, status: str, origin: str, user = None):
        app.cookie, app.expires_at, app.ip, app.ua, app.status, app.origin, app.user = cookie, expires_at, ip, ua, status, origin, user

class Routes:
    __slots__ = ("login", "login_completion", "logout", "unauth_redirect", "auth_redirect")
    def __init__(app, login: str = "/auth/oauth/google", login_completion: str = "/auth/oauth/google/completion", logout: str = "/auth/oauth/google/logout", unauth_redirect: str = "/login", auth_redirect: str = "/"):
        io.set_from_args(app, locals(), (str,))

class Middleware:
    __slots__ = ()
    def __init__(app):
        ...

    def __call__(app, fn, *args, **kwargs):
        return app.protected_routes(fn)

    async def handler(app, r: io.BlazeioProtocol):
        cookies = r.cookies()
        r.store[app.cookie.name] = None

        if not (cookie := cookies.get(app.cookie.name)):
            raise io.Abort("Unauthorized", 403)

            raise io.Abort("", 302, io.ddict(Location = app.routes.unauth_redirect))

        if not (session := await app.session_cache.get(cookie)):
            raise io.Abort("Invalid credentials", 403)

            raise io.Abort("", 302, io.ddict(Location = app.routes.unauth_redirect))

        r.store[app.cookie.name] = io.ddict(cookie = cookie, session = session)

        return r.store[app.cookie.name]

    async def before_middleware(app, r: io.BlazeioProtocol):
        await app.model.before_middleware(r)
        if r.path in app.protected_routes:
            await app.handler(r)

class Auth(Middleware):
    __slots__ = ("protected_routes", "__io_routes_map__", "model", "cookie", "client", "session_cache", "routes")
    def __init__(app, cookie: Cookie, client: Client, routes: Routes = Routes(), max_size: int = 10000):
        app.protected_routes, app.__io_routes_map__, app.model, app.cookie, app.client, app.session_cache, app.routes = io.Routemanager(), io.ddict(), model, cookie, client, SessionCache(max_size = max_size, expires_at_key = "expires_at"), routes

        app.create_routes()

    def create_routes(app):
        async def login_initialize_wrapper(r: io.BlazeioProtocol, route: str = app.routes.login):
            return await app.initialize(r)

        async def login_finalize_wrapper(r: io.BlazeioProtocol, route: str = app.routes.login_completion):
            return await app.finalize(r)

        app.__io_routes_map__[app.routes.login] = login_initialize_wrapper
        app.__io_routes_map__[app.routes.login_completion] = login_finalize_wrapper

        initialize_model = model("form", origin = io.ddict(type = str, default = ""))(login_initialize_wrapper)
        finalize_model = model("form", code = io.ddict(type = str))(login_finalize_wrapper)

    async def session(app, r: io.BlazeioProtocol):
        r.store.cookies = r.cookies()
        r.store[app.cookie.name] = None

        if not (cookie := r.store.cookies.get(app.cookie.name)):
            raise io.Abort("Unauthorized", 403)

        if not (session := await app.session_cache.get(cookie)) or session.ip != r.ip_host:
            raise io.Abort("Invalid credentials", 403)

        r.store[app.cookie.name] = io.ddict(cookie = cookie, session = session)

        return r.store[app.cookie.name]

    async def initialize(app, r: io.BlazeioProtocol):
        r.form.cookie, r.form.expires, r.form.ip, r.form.ua = await app.session_cache.gen(), io.dt.now(io.UTC) + io.timedelta(seconds = app.cookie.pending_session_ttl), r.ip_host, r.headers.get("User-agent", "")

        await app.session_cache.add(r.form.cookie, session := Session(r.form.cookie, r.form.expires.isoformat(), r.form.ip, r.form.ua, "PENDING", r.form.origin))

        r.set_cookie(app.cookie.name, r.form.cookie, r.form.expires.strftime("%a, %d %b %Y %H:%M:%S UTC"), **app.cookie.options)
        
        raise io.Abort("", 302, io.ddict(location = "%s?client_id=%s&redirect_uri=%s&response_type=code&scope=%s" % ( "https://accounts.google.com/o/oauth2/v2/auth", app.client.id, "https://%s%s" % (app.client.origin, app.routes.login_completion), "openid%20email%20profile")))

    async def finalize(app, r: io.BlazeioProtocol):
        session = await app.session(r)
        await app.session_cache.remove(session.cookie)

        async with io.getSession.post("https://oauth2.googleapis.com/token", form_urlencoded = io.ddict(grant_type = "authorization_code", client_id = app.client.id, client_secret = app.client.secret, redirect_uri  = "https://%s/auth/oauth/completion" % app.client.origin, code = r.form.code)) as resp:
            if not resp.ok(): raise io.Abort("Google token exchange failed: %s" % await resp.text(), 403)
            token = await resp.json()

        profile = await io.getSession.fetch.get("https://www.googleapis.com/oauth2/v3/userinfo", io.ddict(Authorization = "Bearer %s" % token.access_token))

        if not profile.get("email_verified"):
            raise io.Abort("Google account email is not verified", 403)

        r.form.expires, r.form.ua, r.form.ip = io.dt.now(io.UTC) + io.timedelta(seconds = app.cookie.expires_after), r.headers.get("User-agent", ""), r.ip_host

        r.form.cookie = await app.session_cache.gen()

        session = Session(r.form.cookie, app.cookie.expires_after, session.session.ip, session.session.ua, "Authenticated", session.session.origin, io.ddict(token = token, user = profile))

        await app.session_cache.add(r.form.cookie, session)

        r.set_cookie(app.cookie.name, r.form.cookie, r.form.expires.strftime("%a, %d %b %Y %H:%M:%S UTC"), **app.cookie.options)

        raise io.Abort("Authentication successful", 302, {"Location": session.origin or app.routes.auth_redirect})

if __name__ == "__main__":
    ...