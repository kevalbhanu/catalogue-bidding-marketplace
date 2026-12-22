"""In-memory pub/sub for auction Server-Sent Events.

SINGLE PROCESS ONLY: subscribers live in this process's memory. Running several
Uvicorn workers or replicas needs a shared broker (e.g. Redis or PostgreSQL
LISTEN/NOTIFY); events published in one process would never reach another's clients.
"""

import asyncio
import itertools
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MAX_QUEUE_SIZE = 50  # per subscriber; a client further behind than this is dropped

_event_ids = itertools.count(1)


@dataclass(frozen=True)
class AuctionEvent:
    type: str  # auction_started | bid_placed | auction_extended | auction_ended | auction_settled
    product_id: uuid.UUID
    auction_id: uuid.UUID
    data: dict[str, Any]
    id: str = field(default_factory=lambda: str(next(_event_ids)))
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    def payload(self) -> dict[str, Any]:
        return {
            "event_id": self.id,
            "type": self.type,
            "product_id": str(self.product_id),
            "auction_id": str(self.auction_id),
            "timestamp": self.timestamp.isoformat(),
            **self.data,
        }


class Subscription:
    def __init__(self, product_id: uuid.UUID) -> None:
        self.product_id = product_id
        self.queue: asyncio.Queue[AuctionEvent | None] = asyncio.Queue(MAX_QUEUE_SIZE)


class Broadcaster:
    def __init__(self) -> None:
        self._subscribers: dict[uuid.UUID, set[Subscription]] = {}

    def subscribe(self, product_id: uuid.UUID) -> Subscription:
        subscription = Subscription(product_id)
        self._subscribers.setdefault(product_id, set()).add(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        group = self._subscribers.get(subscription.product_id)
        if group is None:
            return
        group.discard(subscription)
        if not group:
            del self._subscribers[subscription.product_id]

    def subscriber_count(self, product_id: uuid.UUID) -> int:
        return len(self._subscribers.get(product_id, ()))

    def publish(self, event: AuctionEvent) -> None:
        """Deliver to this auction's subscribers only. Never blocks.

        A subscriber whose queue is full is dropped (its stream ends with a None
        sentinel); the browser reconnects and refetches authoritative state.
        """
        for subscription in list(self._subscribers.get(event.product_id, ())):
            try:
                subscription.queue.put_nowait(event)
            except asyncio.QueueFull:
                self.unsubscribe(subscription)
                while not subscription.queue.empty():
                    subscription.queue.get_nowait()
                subscription.queue.put_nowait(None)


broadcaster = Broadcaster()
