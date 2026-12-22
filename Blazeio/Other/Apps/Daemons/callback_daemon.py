# ./Other/Apps/Daemons/callback_daemon.py
import Blazeio as io

class CbDaemon:
    __slots__ = ("callbacks", "event", "asleep", "task")
    def __init__(app, callbacks, event: (io.SharpEvent, None) = None, asleep: int = 60):
        app.callbacks, app.event, app.asleep, app.task = list(callbacks), event or io.SharpEvent(), asleep, io.create_task(app.daemon())

    async def daemon(app):
        while True:
            try:
                await app.event.wait_clear()
                for callback in app.callbacks:
                    if io.iscoroutinefunction(callback):
                        await callback()
                    else:
                        callback()
    
                await io.sleep(app.asleep) # Sleep in between to avoid rapid wakeups
            except Exception as e:
                await io.plog.b_red("callback_daemon.daemon", "An error occured", *await (io.traceback_logger(e, frmt_only = True)))

if __name__ == "__main__": ...