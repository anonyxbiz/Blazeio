# ./Other/Apps/Oauth/Google/sessions.py
import Blazeio as io
import Blazeio.Other.Apps.Daemons.callback_daemon as callback_daemon

class SessionCache:
    __slots__ = ("sessions", "max_size", "expires_at_key", "ttl", "cond", "daemon", "perf_counter",)
    def __init__(app, max_size: int = 10000, expires_at_key: str = "expires_at", ttl: int = int(60**2)):
        app.sessions, app.max_size, app.expires_at_key, app.ttl, app.perf_counter = io.ddict(), max_size, expires_at_key, ttl, io.perf_counter()
        app.cond, app.daemon = io.ioCondition(), io.Scope.callback_daemon.CbDaemon((app.cleaner,))

    def session_expired(app, session):
        return io.perf_counter() - session.perf_counter >= app.ttl

    async def cleaner(app):
        if (io.perf_counter() - app.perf_counter) <= app.ttl: return
  
        app.perf_counter = io.perf_counter()

        for i in list(app.sessions.keys()):
            if app.session_expired(app.sessions[i]):
                await app.remove(i)

    async def drain_sessions(app):
        async with app.cond:
            if len(app.sessions) >= app.max_size:
                sessions = []
                for i in app.sessions:
                    sessions.append(i)
                    if len(sessions) >= int(app.max_size * 10 / 100): break

                for i in sessions:
                    await app.remove(i)

    async def remove(app, key):
        async with app.cond:
            return app.sessions.pop(key, None)

    async def add(app, cookie: str, session):
        async with app.cond:
            app.sessions[cookie] = (cache := io.ddict(session = session, perf_counter = io.perf_counter()))
            app.daemon.event.set()
            return cache.session

    async def get(app, cookie: str):
        if (cache := app.sessions.get(cookie)):
            if app.session_expired(cache):
                await app.remove(cookie)
            else:
                return cache.session

    async def gen(app):
        while await app.get(id := "%s:%s" % (io.uuid4(), io.uuid4())):
            ...
        return id

if __name__ == "__main__": ...