"""SSE: broadcaster behaviour, commit-ordering of events, and the live HTTP stream."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Bid, Product, RoleName
from app.modules.auctions import router as auction_router
from app.services import auction_service
from app.services.auction_events import (
    MAX_QUEUE_SIZE,
    AuctionEvent,
    Broadcaster,
    broadcaster,
)
from app.services.auction_service import place_bid
from tests.helpers import create_user, make_auction, make_category

SETTINGS = get_settings()


def event(product_id, auction_id=None, type_="bid_placed", **data) -> AuctionEvent:
    return AuctionEvent(type_, product_id, auction_id or uuid.uuid4(), data)


# ------------------------------------------------------------ broadcaster only
def test_events_reach_only_subscribers_of_that_auction() -> None:
    hub = Broadcaster()
    a, b = uuid.uuid4(), uuid.uuid4()
    first, second, other = hub.subscribe(a), hub.subscribe(a), hub.subscribe(b)
    hub.publish(event(a, current_price="1"))
    assert first.queue.qsize() == second.queue.qsize() == 1  # multiple subscribers
    assert other.queue.qsize() == 0  # routing by auction
    got = first.queue.get_nowait()
    assert (
        got.payload()["current_price"] == "1" and got.payload()["type"] == "bid_placed"
    )
    assert {"event_id", "auction_id", "product_id", "timestamp"} <= set(got.payload())


def test_unsubscribe_cleans_up_and_is_idempotent() -> None:
    hub = Broadcaster()
    pid = uuid.uuid4()
    sub = hub.subscribe(pid)
    assert hub.subscriber_count(pid) == 1
    hub.unsubscribe(sub)
    hub.unsubscribe(sub)
    assert hub.subscriber_count(pid) == 0 and pid not in hub._subscribers
    hub.publish(event(pid))  # publishing to nobody is fine


def test_slow_subscriber_is_dropped_instead_of_growing_memory() -> None:
    hub = Broadcaster()
    pid = uuid.uuid4()
    slow, healthy = hub.subscribe(pid), hub.subscribe(pid)
    for _ in range(MAX_QUEUE_SIZE):
        hub.publish(event(pid))
        healthy.queue.get_nowait()  # the healthy client keeps up
    hub.publish(event(pid))  # one more than the slow client's queue can hold
    assert hub.subscriber_count(pid) == 1  # only the healthy one remains
    assert slow.queue.qsize() == 1 and slow.queue.get_nowait() is None  # end-of-stream
    assert healthy.queue.qsize() == 1
    assert slow.queue.maxsize == MAX_QUEUE_SIZE


# --------------------------------------------------------- commit ordering
async def world(session_maker, **kwargs):
    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    product_id = await make_auction(session_maker, seller.id, category.id, **kwargs)
    buyer = await create_user(session_maker, "buyer@example.com", (RoleName.BUYER,))
    return seller, buyer, product_id


async def test_accepted_bid_publishes_after_commit_and_without_private_data(
    session_maker,
) -> None:
    _, buyer, pid = await world(session_maker)
    sub = broadcaster.subscribe(pid)
    try:
        async with session_maker() as session:
            await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
        evt = sub.queue.get_nowait()
        # When the event is visible, the bid is already durable in the database.
        async with session_maker() as session:
            assert await session.scalar(select(func.count(Bid.id))) == 1
        payload = evt.payload()
        assert evt.type == "bid_placed" and sub.queue.empty()
        assert payload["current_price"] == "150.00" and payload["bid_count"] == 1
        assert (
            payload["bid"]["bidder_name"] == "Test U." and payload["status"] == "LIVE"
        )
        assert "@" not in json.dumps(payload)
    finally:
        broadcaster.unsubscribe(sub)


async def test_rejected_bid_publishes_nothing(session_maker) -> None:
    seller, buyer, pid = await world(session_maker)
    sub = broadcaster.subscribe(pid)
    try:
        for who, amount in ((buyer, "100.50"), (seller, "500")):
            async with session_maker() as session:
                with pytest.raises(Exception):  # noqa: B017  too low / own listing
                    await place_bid(session, SETTINGS, who, pid, Decimal(amount))
        assert sub.queue.empty()
    finally:
        broadcaster.unsubscribe(sub)


async def test_failed_commit_publishes_nothing(session_maker, monkeypatch) -> None:
    _, buyer, pid = await world(session_maker)
    sub = broadcaster.subscribe(pid)

    async def boom(self):
        raise RuntimeError("commit failed")

    try:
        async with session_maker() as session:
            monkeypatch.setattr(AsyncSession, "commit", boom)
            with pytest.raises(RuntimeError):
                await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
            monkeypatch.undo()
        assert sub.queue.empty()
    finally:
        broadcaster.unsubscribe(sub)


async def test_extension_emits_a_second_event_with_the_new_end(session_maker) -> None:
    _, buyer, pid = await world(session_maker)
    async with session_maker() as session:
        end = (await session.get(Product, pid)).auction_end_at
    sub = broadcaster.subscribe(pid)
    try:
        async with session_maker() as session:
            result = await place_bid(
                session,
                SETTINGS,
                buyer,
                pid,
                Decimal(150),
                now=end - timedelta(seconds=5),
            )
        types = [sub.queue.get_nowait().type for _ in range(sub.queue.qsize())]
        assert types == ["bid_placed", "auction_extended"]
        assert result.extended
    finally:
        broadcaster.unsubscribe(sub)


async def test_worker_lifecycle_and_settlement_events(session_maker) -> None:
    _seller, buyer, pid = await world(
        session_maker,
        start=datetime.now(UTC) - timedelta(hours=3),
        end=datetime.now(UTC) - timedelta(minutes=5),
    )
    async with session_maker() as session:
        await place_bid(
            session,
            SETTINGS,
            buyer,
            pid,
            Decimal(150),
            now=datetime.now(UTC) - timedelta(hours=1),
        )
    sub = broadcaster.subscribe(pid)
    try:
        async with session_maker() as session:
            await auction_service.advance(session, pid)
        events = [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]
        assert [e.type for e in events] == ["auction_ended", "auction_settled"]
        settled = events[-1].payload()
        assert settled["has_winner"] is True and settled["winning_amount"] == "150.00"
        assert settled["winner_name"] == "Test U." and settled["status"] == "SETTLED"
        assert "@" not in json.dumps(settled) and settled["settled_at"]
        async with session_maker() as session:  # idempotent: no second event
            await auction_service.advance(session, pid)
        assert sub.queue.empty()
    finally:
        broadcaster.unsubscribe(sub)


# ------------------------------------------------------------- live HTTP stream
class Stream:
    """Drives the real ASGI app for one SSE request (httpx cannot stream ASGI)."""

    def __init__(self, path: str) -> None:
        from app.main import app

        self.messages: list[dict] = []
        self._disconnect = asyncio.Event()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"host", b"localhost")],
            "server": ("localhost", 80),
            "client": ("127.0.0.1", 1),
            "scheme": "http",
            "root_path": "",
        }

        async def receive():
            await self._disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            self.messages.append(message)

        self.task = asyncio.create_task(app(scope, receive, send))

    @property
    def text(self) -> str:
        return "".join(
            m.get("body", b"").decode()
            for m in self.messages
            if m["type"] == "http.response.body"
        )

    async def until(self, needle: str) -> None:
        for _ in range(200):
            if needle in self.text:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"{needle!r} never arrived; got {self.text!r}")

    async def close(self) -> None:
        self._disconnect.set()
        await asyncio.wait_for(self.task, 5)


async def test_http_stream_delivers_events_heartbeats_and_cleans_up(
    client, session_maker, monkeypatch
) -> None:
    monkeypatch.setattr(auction_router, "HEARTBEAT_SECONDS", 0.1)
    _, buyer, pid = await world(session_maker)
    stream = Stream(f"/api/products/{pid}/auction/events")
    await stream.until(": ping")  # heartbeat
    assert broadcaster.subscriber_count(pid) == 1
    start = next(m for m in stream.messages if m["type"] == "http.response.start")
    headers = dict(start["headers"])
    assert headers[b"content-type"].startswith(b"text/event-stream")
    assert headers[b"cache-control"] == b"no-cache"
    async with session_maker() as session:
        await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
    await stream.until("event: bid_placed")
    assert '"current_price": "150.00"' in stream.text and "id: " in stream.text
    await stream.close()
    assert broadcaster.subscriber_count(pid) == 0  # disconnect removed the subscription


async def test_stream_for_other_auctions_receives_nothing(
    client, session_maker, monkeypatch
) -> None:
    monkeypatch.setattr(auction_router, "HEARTBEAT_SECONDS", 0.1)
    seller, buyer, pid = await world(session_maker)
    other_category = await make_category(session_maker, "Other")
    other = await make_auction(
        session_maker, seller.id, other_category.id, title="Other lot"
    )
    stream = Stream(f"/api/products/{other}/auction/events")
    await stream.until(": ping")
    async with session_maker() as session:
        await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
    await asyncio.sleep(0.3)
    assert "bid_placed" not in stream.text
    await stream.close()


async def test_stream_does_not_hold_a_database_connection(
    client, session_maker, engine, monkeypatch
) -> None:
    monkeypatch.setattr(auction_router, "HEARTBEAT_SECONDS", 0.1)
    _, _, pid = await world(session_maker)
    stream = Stream(f"/api/products/{pid}/auction/events")
    await stream.until(": ping")
    async with (
        engine.connect() as connection
    ):  # the pool is NullPool: count server sessions
        from sqlalchemy import text

        idle_in_tx = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                " AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
            )
        )
    assert idle_in_tx == 0
    await stream.close()


async def test_schedule_edit_does_not_swallow_the_started_event(session_maker) -> None:
    """A seller moving the start into the past must still produce auction_started."""
    _, _, pid = await world(
        session_maker,
        start=datetime.now(UTC) + timedelta(hours=1),
        end=datetime.now(UTC) + timedelta(hours=3),
    )
    async with session_maker() as session:  # what product_service does on edit
        product = await auction_service.repo.lock_product(session, pid)
        product.auction_start_at = datetime.now(UTC) - timedelta(minutes=1)
        await auction_service.sync_with_product(session, product)
        await session.commit()
    sub = broadcaster.subscribe(pid)
    try:
        async with session_maker() as session:
            await auction_service.advance(session, pid)
        assert [e.type for e in _drain(sub)] == ["auction_started"]
    finally:
        broadcaster.unsubscribe(sub)


async def test_events_and_bid_response_carry_the_currency(session_maker) -> None:
    _, buyer, pid = await world(session_maker)
    sub = broadcaster.subscribe(pid)
    try:
        async with session_maker() as session:
            accepted = await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
        assert accepted.currency == "INR"
        assert _drain(sub)[0].payload()["currency"] == "INR"
    finally:
        broadcaster.unsubscribe(sub)


def _drain(sub) -> list[AuctionEvent]:
    return [sub.queue.get_nowait() for _ in range(sub.queue.qsize())]


async def test_event_committed_right_after_the_response_starts_is_delivered(
    client, session_maker
) -> None:
    """The browser's onopen refetch (and any later commit) can only happen after the
    response headers are sent; the subscription must already exist by then."""
    _, buyer, pid = await world(session_maker)
    stream = Stream(f"/api/products/{pid}/auction/events")
    for _ in range(5000):  # wait for the headers only: what triggers EventSource.onopen
        if any(m["type"] == "http.response.start" for m in stream.messages):
            break
        await asyncio.sleep(0.001)
    else:
        raise AssertionError("response never started")
    async with session_maker() as session:  # a commit right after "onopen"
        await place_bid(session, SETTINGS, buyer, pid, Decimal(150))
    await stream.until("event: bid_placed")
    await stream.close()
