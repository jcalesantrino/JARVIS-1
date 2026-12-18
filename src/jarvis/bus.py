from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable


@dataclass(frozen=True)
class Event:
    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    """Simple async pub/sub bus for JARVIS modules."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, topic: str, handler: Handler) -> None:
        self._subscribers[topic].append(handler)

    async def publish(self, event: Event) -> None:
        handlers = list(self._subscribers.get(event.topic, ()))
        if handlers:
            await asyncio.gather(*(handler(event) for handler in handlers))
