"""Host-thread call marshalling for FreeCAD solver-framework tasks."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future

__all__ = ["HostThread"]


class HostThread:
    """Execute callables on the thread that owns the FreeCAD document.

    FreeCAD's solver framework runs task bodies in a worker thread, while
    document reads and result publication must happen on the host application
    thread. Callables submitted from another thread are queued and executed on
    the owning thread: either while it waits for a blocking run to finish, or
    from a queued Qt invocation during an asynchronous GUI run.
    """

    def __init__(self) -> None:
        self._host_thread = threading.get_ident()
        self._lock = threading.Lock()
        self._queue: deque[tuple[Callable[[], object], Future[object]]] = deque()
        self._wake: Callable[[], None] | None = None
        self._wake_owner: object | None = None
        self._bind_qt_invoker()

    def call(self, function: Callable[[], object]) -> object:
        """Run *function* on the host thread and return its result.

        When the caller already is the host thread, *function* runs immediately.
        Otherwise the call blocks until the host thread has executed it.
        """
        if threading.get_ident() == self._host_thread:
            return function()
        future: Future[object] = Future()
        with self._lock:
            self._queue.append((function, future))
        wake = self._wake
        if wake is not None:
            wake()
        return future.result()

    def wait(self, thread: threading.Thread | None) -> None:
        """Join *thread* while draining host calls on the calling host thread."""
        if thread is None:
            self._drain()
            return
        while thread.is_alive():
            self._drain()
            thread.join(timeout=0.01)
        self._drain()
        thread.join()

    def _drain(self) -> None:
        if threading.get_ident() != self._host_thread:
            raise RuntimeError("host calls can only be drained on their owning thread")
        while True:
            with self._lock:
                if not self._queue:
                    return
                function, future = self._queue.popleft()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = function()
            except BaseException as error:
                future.set_exception(error)
            else:
                future.set_result(result)

    def _bind_qt_invoker(self) -> None:
        try:
            import FreeCAD

            if not getattr(FreeCAD, "GuiUp", False):
                return
            from PySide6 import QtCore
        except ImportError:
            return

        class _HostInvoker(QtCore.QObject):
            drain_requested = QtCore.Signal()

            def __init__(self, host: HostThread) -> None:
                super().__init__()
                self._host = host
                self.drain_requested.connect(self._drain, QtCore.Qt.ConnectionType.QueuedConnection)

            @QtCore.Slot()
            def _drain(self) -> None:
                self._host._drain()

        invoker = _HostInvoker(self)
        self._wake_owner = invoker
        self._wake = invoker.drain_requested.emit
