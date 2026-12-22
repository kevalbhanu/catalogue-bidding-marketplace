"""Background loop that starts, ends and settles auctions.

Single process: it is started from the FastAPI lifespan. With several processes the
loops would all run (safe, because every step re-checks under row locks, but wasteful);
a scheduler or leader election would be needed. Restart-safe: all state is in PostgreSQL.
"""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories import auction_repository
from app.services import auction_service

logger = logging.getLogger(__name__)
BATCH_SIZE = 50  # per tick; a larger backlog drains over successive ticks


async def process_due_auctions(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    batch_size: int = BATCH_SIZE,
) -> int:
    """One worker iteration. Returns how many auctions were examined."""
    now = now or datetime.now(UTC)
    async with session_maker() as session:
        product_ids = await auction_repository.due_product_ids(session, now, batch_size)
    for product_id in product_ids:
        try:
            async with session_maker() as session:  # one transaction scope each
                await auction_service.advance(session, product_id, now=now)
        except Exception:  # keep the loop alive; retried on the next tick
            logger.exception("Auction processing failed for product %s", product_id)
    return len(product_ids)


class AuctionWorker:
    def __init__(
        self, session_maker: async_sessionmaker[AsyncSession], interval: float
    ) -> None:
        self._session_maker = session_maker
        self._interval = interval
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():  # never two loops per process
            self._task = asyncio.create_task(self._run(), name="auction-worker")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await process_due_auctions(self._session_maker)
            except Exception:  # e.g. database briefly unavailable
                logger.exception("Auction worker iteration failed")
            await asyncio.sleep(self._interval)
