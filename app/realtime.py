"""Real-time stream: every agent step is pushed to the browser as it happens (Server-Sent Events).

Agents run in worker threads, so items are handed to the asyncio event loop with
call_soon_threadsafe. In production: Firestore listeners, Pub/Sub push or WebSockets.
"""
import asyncio
from contextvars import ContextVar

current_clinic: ContextVar[str | None] = ContextVar("current_clinic", default=None)
_loop: asyncio.AbstractEventLoop | None = None
_queues: set[asyncio.Queue] = set()


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def subscribe() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _queues.add(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _queues.discard(q)


def broadcast(item: dict) -> None:
    if _loop is None or not _queues:
        return
    for q in list(_queues):
        try:
            _loop.call_soon_threadsafe(_put, q, item)
        except RuntimeError:          # loop closed (shutdown / tests)
            pass


def _put(q: asyncio.Queue, item: dict) -> None:
    if not q.full():
        q.put_nowait(item)
