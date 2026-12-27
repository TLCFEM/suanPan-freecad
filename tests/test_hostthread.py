"""Tests for host-thread marshalling."""

from __future__ import annotations

import threading

from suanpan_fem.adapters.freecad.hostthread import HostThread


def test_call_on_host_thread_runs_immediately() -> None:
    host = HostThread()
    host_thread = threading.get_ident()
    assert host.call(threading.get_ident) == host_thread


def test_call_from_worker_runs_on_host_thread() -> None:
    host = HostThread()
    host_thread = threading.get_ident()
    results: list[int] = []

    def worker() -> None:
        results.append(host.call(threading.get_ident))

    thread = threading.Thread(target=worker)
    thread.start()
    host.wait(thread)

    assert results == [host_thread]
    assert not thread.is_alive()


def test_call_propagates_worker_exceptions() -> None:
    host = HostThread()
    errors: list[str] = []

    def worker() -> None:
        def fail() -> object:
            raise ValueError("boom")

        try:
            host.call(fail)
        except ValueError as error:
            errors.append(str(error))

    thread = threading.Thread(target=worker)
    thread.start()
    host.wait(thread)

    assert errors == ["boom"]
