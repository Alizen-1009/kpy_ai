"""Monitor machine ownership and memory while a blocking model request is in flight."""
import contextlib
import os
import signal
import threading
import traceback
from pathlib import Path
import site_guard as g
from engine_watch import OwnedModelFailure,watch


class ResourceDrift(BaseException):
    """Leave the current inference immediately so the owner can protect the site."""


@contextlib.contextmanager
def monitored(rows,path):
    path=Path(path)
    stopped=threading.Event()
    errors=[]
    prior=signal.getsignal(signal.SIGUSR1)
    def interrupt(signum,frame):
        if errors and isinstance(errors[-1],OwnedModelFailure):
            raise OwnedModelFailure(str(errors[-1]))
        raise ResourceDrift(('live 910C resource or owner changed',repr(errors[-1]) if errors else path))
    def check():
        while not stopped.wait(12):
            try:watch(rows,path,False)
            except BaseException as exc:
                errors.append(exc)
                try:
                    g.volume(path.parent)
                    g.append(path,{'utc':g.now(),'guard_failure':repr(exc),'traceback':traceback.format_exc()})
                finally:
                    if not stopped.is_set():os.kill(os.getpid(),signal.SIGUSR1)
                return
    watch(rows,path,False)
    signal.signal(signal.SIGUSR1,interrupt)
    thread=threading.Thread(target=check,daemon=True)
    thread.start()
    try:yield
    finally:
        stopped.set()
        thread.join(timeout=70)
        signal.signal(signal.SIGUSR1,prior)
    if errors:
        if isinstance(errors[-1],OwnedModelFailure):raise errors[-1]
        raise ResourceDrift(repr(errors[-1]))
