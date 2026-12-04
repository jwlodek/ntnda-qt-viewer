"""Scalar PV access over PVAccess (p4p) or Channel Access (aioca)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from collections.abc import Callable
from typing import Any, Protocol

from aioca import FORMAT_CTRL, CANothing, caget, camonitor, caput
from p4p.client.thread import Context, Disconnected

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0

_ca_loop: asyncio.AbstractEventLoop | None = None
_ca_loop_lock = threading.Lock()


def _get_ca_loop() -> asyncio.AbstractEventLoop:
    """Return a shared asyncio loop, running in a daemon thread, for aioca."""
    global _ca_loop
    with _ca_loop_lock:
        if _ca_loop is None:
            loop = asyncio.new_event_loop()
            threading.Thread(target=loop.run_forever, name="aioca", daemon=True).start()
            logger.debug("Started Channel Access event loop thread")
            _ca_loop = loop
        return _ca_loop


class _Subscription(Protocol):
    def close(self) -> None: ...


def is_disconnect(value: object) -> bool:
    """Whether a monitor value from either protocol reports a disconnect."""
    return isinstance(value, (Disconnected, CANothing))


def enum_choices(value: object) -> tuple[str, ...]:
    """Choices of an enum monitor value from either protocol, or ``()``."""
    enums = getattr(value, "enums", None)  # aioca, with FORMAT_CTRL
    if enums:
        return tuple(str(e) for e in enums)
    raw = getattr(value, "raw", None)  # p4p NTEnum
    try:
        return tuple(str(c) for c in raw["value.choices"])  # type: ignore[index]
    except Exception:
        return ()


class _CASubscription:
    """Closes an aioca subscription on the CA event loop."""

    def __init__(self, subscription: _Subscription) -> None:
        self._subscription = subscription

    def close(self) -> None:
        async def close() -> None:
            self._subscription.close()

        # Wait so the close can't race aioca's atexit teardown.
        asyncio.run_coroutine_threadsafe(close(), _get_ca_loop()).result()


class _EpicsClient:
    """Get, put and monitor scalar PVs over PVAccess or Channel Access.

    Monitor callbacks run on a worker thread and receive each new value, or
    a value for which :func:`is_disconnect` is true when the PV disconnects.
    """

    def __init__(self, use_ca: bool = False) -> None:
        self.use_ca = use_ca
        self._ctxt: Context | None = None if use_ca else Context("pva")

    @property
    def protocol(self) -> str:
        return "Channel Access" if self.use_ca else "PVAccess"

    def get(self, name: str, timeout: float = _TIMEOUT) -> object:
        if self._ctxt is not None:
            return self._ctxt.get(name, timeout=timeout)
        future = asyncio.run_coroutine_threadsafe(
            caget(name, timeout=timeout), _get_ca_loop()
        )
        return future.result(timeout + 1.0)

    def put(self, name: str, value: object) -> None:
        """Write ``value`` without waiting for the put to complete."""
        if self._ctxt is not None:
            self._ctxt.put(name, value, wait=False)
            return
        future = asyncio.run_coroutine_threadsafe(
            caput(name, value, timeout=_TIMEOUT), _get_ca_loop()
        )

        def log_failure(done: concurrent.futures.Future[Any]) -> None:
            if done.exception() is not None:
                logger.error("Failed to write %s=%s: %s", name, value, done.exception())

        future.add_done_callback(log_failure)

    def monitor(self, name: str, callback: Callable[[object], None]) -> _Subscription:
        if self._ctxt is not None:
            return self._ctxt.monitor(name, callback, notify_disconnect=True)

        async def subscribe() -> _Subscription:
            # camonitor must be created from within the running loop.
            return camonitor(name, callback, format=FORMAT_CTRL, notify_disconnect=True)

        subscription = asyncio.run_coroutine_threadsafe(
            subscribe(), _get_ca_loop()
        ).result()
        return _CASubscription(subscription)

    def close(self) -> None:
        if self._ctxt is not None:
            self._ctxt.close()
            self._ctxt = None
