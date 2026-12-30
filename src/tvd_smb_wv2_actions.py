"""One nonblocking foreground prompt per native window."""
from threading import Lock
from time import monotonic


class OneDesktopPrompt:
    def __init__(self, clock=monotonic):
        self._clock=clock
        self._pending=None
        self._serial=0
        self._lock=Lock()

    def clear(self):
        with self._lock:
            self._pending=None

    def offer(self, hwnd, foreground, callback, post):
        if not hwnd or hwnd!=foreground or not callable(callback):
            return False
        with self._lock:
            now=self._clock()
            if self._pending is not None and now<self._pending[2]:
                return False
            if self._serial>=2**31-1:  # Never reuse an old message token.
                return False
            self._serial+=1
            token=self._serial
            self._pending=(token,hwnd,now+1.0,callback)
        try:
            if post(hwnd,token):
                return True
        except OSError:
            pass
        with self._lock:
            if self._pending is not None and self._pending[0]==token:
                self._pending=None
        return False

    def dispatch(self, receiver, main, foreground, token):
        with self._lock:
            pending=self._pending
            if pending is None or pending[0]!=token or pending[1]!=receiver:
                return False
            self._pending=None
            if not main or receiver!=main or receiver!=foreground or self._clock()>=pending[2]:
                return False
        pending[3]()
        return True
