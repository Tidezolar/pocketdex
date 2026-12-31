"""In-process publish/subscribe bus for WebSocket clients."""
from __future__ import annotations

import asyncio


class EventBus:
    def __init__(self, max_queue: int = 2000):
        self._subs: set[asyncio.Queue] = set()
        self._max_queue = max_queue

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_queue)
        self._subs.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subs.discard(queue)

    def subscriber_count(self) -> int:
        return len(self._subs)

    def publish(self, event: dict) -> None:
        for queue in list(self._subs):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass