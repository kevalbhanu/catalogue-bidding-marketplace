"""Settlement rules, idempotency and the background worker iteration."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import Auction, AuctionStatus, Bid, Product, RoleName
from app.services import auction_service
from app.services.auction_service import place_bid
from app.workers import auction_worker
from app.workers.auction_worker import AuctionWorker, process_due_auctions
from tests.helpers import create_user, make_auction, make_category

SETTINGS = get_settings()


class Fixture:
    def __init__(self, session_maker, seller, category):
        self.session_maker, self.seller, self.category = session_maker, seller, category
        self.start = datetime.now(UTC) - timedelta(hours=3)
        self.end = datetime.now(UTC) - timedelta(minutes=10)  # already over

    async def auction(self, *, reserve=None, bids=(), title="Lot", end=None):
        product_id = await make_auction(
            self.session_maker,
            self.seller.id,
            self.category.id,
            title=title,
            reserve=reserve,
            start=self.start,
            end=end or self.end,
        )
        for index, amount in enumerate(bids):
            buyer = await create_user(
                self.session_maker,
                f"{title}-b{index}@example.com",
                (RoleName.BUYER,),
                full_name=f"Buyer{index} Person",
            )
            async with self.session_maker() as session:
                await place_bid(
                    session,
                    SETTINGS,
                    buyer,
                    product_id,
                    Decimal(amount),
                    now=self.start + timedelta(minutes=10 * (index + 1)),
                )
        return product_id

    async def settle(self, product_id, now=None):
        async with self.session_maker() as session:
            return await auction_service.settle(session, product_id, now=now)

    async def row(self, product_id):
        async with self.session_maker() as session:
            return await session.scalar(
                select(Auction).where(Auction.product_id == product_id)
            )


@pytest.fixture
async def fx(session_maker):
    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    return Fixture(session_maker, seller, category)


async def test_no_bids_settles_without_a_winner(fx) -> None:
    pid = await fx.auction()
    assert await fx.settle(pid) is True
    row = await fx.row(pid)
    assert row.status is AuctionStatus.SETTLED and row.settled_at is not None
    assert row.winner_user_id is None and row.winning_bid_amount is None


async def test_highest_bid_wins_without_reserve(fx) -> None:
    pid = await fx.auction(bids=("110", "130", "150"))
    await fx.settle(pid)
    row = await fx.row(pid)
    assert (
        row.winning_bid_amount == Decimal("150.00") and row.winner_user_id is not None
    )
    async with fx.session_maker() as session:
        top = await session.scalar(select(Bid).order_by(Bid.amount.desc()))
        assert row.winner_user_id == top.bidder_id
        assert (
            await session.scalar(select(func.count(Bid.id))) == 3
        )  # history untouched


@pytest.mark.parametrize(
    ("reserve", "bids", "has_winner"),
    [
        ("200.00", ("110", "150"), False),  # reserve not met
        ("150.00", ("110", "150"), True),  # met exactly
        ("120.00", ("110", "150"), True),  # exceeded
        ("500.00", (), False),
    ],
)
async def test_reserve_price_rule(fx, reserve, bids, has_winner) -> None:
    pid = await fx.auction(reserve=reserve, bids=bids)
    await fx.settle(pid)
    row = await fx.row(pid)
    assert (row.winner_user_id is not None) is has_winner
    assert (row.winning_bid_amount is not None) is has_winner
    assert row.status is AuctionStatus.SETTLED and row.bid_count == len(bids)


async def test_public_outcome_after_settlement(client, fx) -> None:
    sold = await fx.auction(bids=("110",), title="Sold")
    missed = await fx.auction(reserve="900.00", bids=("110",), title="Missed")
    empty = await fx.auction(title="Empty")
    for pid in (sold, missed, empty):
        await fx.settle(pid)
    infos = {
        name: (await client.get(f"/api/products/{pid}/auction")).json()
        for name, pid in (("sold", sold), ("missed", missed), ("empty", empty))
    }
    assert infos["sold"]["outcome"] == "SOLD"
    assert infos["sold"]["winner"] == {"name": "Buyer0 P.", "amount": "110.00"}
    assert (
        infos["missed"]["outcome"] == "RESERVE_NOT_MET"
        and infos["missed"]["winner"] is None
    )
    assert infos["empty"]["outcome"] == "NO_BIDS"
    assert all(i["status"] == "SETTLED" and i["settled_at"] for i in infos.values())
    assert "@" not in str(infos) and "900" not in str(infos)


async def test_settlement_is_idempotent(fx) -> None:
    pid = await fx.auction(bids=("110", "120"))
    assert await fx.settle(pid) is True
    first = await fx.row(pid)
    assert await fx.settle(pid) is False
    assert await fx.settle(pid, now=datetime.now(UTC) + timedelta(days=9)) is False
    again = await fx.row(pid)
    assert (again.winner_user_id, again.winning_bid_amount, again.settled_at) == (
        first.winner_user_id,
        first.winning_bid_amount,
        first.settled_at,
    )


async def test_concurrent_settlement_settles_exactly_once(fx) -> None:
    pid = await fx.auction(bids=("110", "120"))
    results = await asyncio.gather(*(fx.settle(pid) for _ in range(6)))
    assert results.count(True) == 1 and results.count(False) == 5
    row = await fx.row(pid)
    assert row.status is AuctionStatus.SETTLED and row.winning_bid_amount == Decimal(
        "120.00"
    )


async def test_auction_still_running_is_not_settled(fx) -> None:
    pid = await fx.auction(bids=("110",), end=datetime.now(UTC) + timedelta(hours=1))
    assert await fx.settle(pid) is False
    assert (await fx.row(pid)).status is AuctionStatus.LIVE


async def test_extended_auction_settles_only_after_the_new_end(fx) -> None:
    end = datetime.now(UTC) + timedelta(hours=1)
    pid = await fx.auction(end=end)
    async with fx.session_maker() as session:
        end = (await session.get(Product, pid)).auction_end_at
    buyer = await create_user(fx.session_maker, "sniper@example.com", (RoleName.BUYER,))
    async with fx.session_maker() as session:
        result = await place_bid(
            session,
            SETTINGS,
            buyer,
            pid,
            Decimal(110),
            now=end - timedelta(seconds=30),
        )
    assert (
        await fx.settle(pid, now=end + timedelta(seconds=1)) is False
    )  # old end passed
    assert (
        await fx.settle(pid, now=result.auction_end_at + timedelta(seconds=1)) is True
    )


async def test_ended_state_is_recorded_before_settlement(fx) -> None:
    pid = await fx.auction(bids=("110",))
    async with fx.session_maker() as session:
        assert await auction_service.end_if_due(session, pid) is True
    assert (await fx.row(pid)).status is AuctionStatus.ENDED
    async with fx.session_maker() as session:
        assert await auction_service.end_if_due(session, pid) is False
    assert await fx.settle(pid) is True  # "after a restart": settles from ENDED


# ----------------------------------------------------------------------- worker
async def test_worker_iteration_starts_ends_and_settles(session_maker, fx) -> None:
    now = datetime.now(UTC)
    ended = await fx.auction(bids=("110",), title="Over")
    future = await make_auction(
        session_maker,
        fx.seller.id,
        fx.category.id,
        title="Future",
        start=now + timedelta(hours=1),
        end=now + timedelta(hours=2),
    )
    # Stored SCHEDULED but the start time has passed: the worker must start it.
    starting = await make_auction(
        session_maker,
        fx.seller.id,
        fx.category.id,
        title="Starting",
        start=now - timedelta(minutes=5),
        end=now + timedelta(hours=2),
    )
    async with session_maker() as session:
        (
            await session.scalar(select(Auction).where(Auction.product_id == starting))
        ).status = AuctionStatus.SCHEDULED
        await session.commit()
    assert await process_due_auctions(session_maker) == 2  # `future` is not due
    assert (await fx.row(ended)).status is AuctionStatus.SETTLED
    assert (await fx.row(starting)).status is AuctionStatus.LIVE
    assert (await fx.row(future)).status is AuctionStatus.SCHEDULED
    assert await process_due_auctions(session_maker) == 0  # nothing left: idempotent


async def test_worker_survives_one_failing_auction_and_retries(
    session_maker, fx, monkeypatch, caplog
) -> None:
    bad = await fx.auction(bids=("110",), title="Bad")
    good = await fx.auction(bids=("110",), title="Good")
    real = auction_service.advance

    async def flaky(session, product_id, *, now=None):
        if product_id == bad:
            raise RuntimeError("boom")
        await real(session, product_id, now=now)

    monkeypatch.setattr(auction_service, "advance", flaky)
    with caplog.at_level(logging.ERROR):
        await process_due_auctions(session_maker)
    assert (await fx.row(good)).status is AuctionStatus.SETTLED
    assert (await fx.row(bad)).status is not AuctionStatus.SETTLED
    assert str(bad) in caplog.text  # logged with the identifier
    monkeypatch.setattr(auction_service, "advance", real)  # the retry succeeds
    await process_due_auctions(session_maker)
    assert (await fx.row(bad)).status is AuctionStatus.SETTLED


async def test_worker_batches_are_bounded(session_maker, fx) -> None:
    for index in range(3):
        await fx.auction(title=f"Lot {index}")
    assert await process_due_auctions(session_maker, batch_size=2) == 2
    assert await process_due_auctions(session_maker, batch_size=2) == 1


async def test_worker_start_stop_and_no_duplicate_tasks(session_maker, fx) -> None:
    pid = await fx.auction(bids=("110",))
    worker = AuctionWorker(session_maker, interval=0.05)
    worker.start()
    first = worker._task
    worker.start()
    assert worker._task is first  # a second start is a no-op
    for _ in range(100):
        if (await fx.row(pid)).status is AuctionStatus.SETTLED:
            break
        await asyncio.sleep(0.05)
    assert (await fx.row(pid)).status is AuctionStatus.SETTLED
    await worker.stop()
    assert first.done() and worker._task is None
    await worker.stop()  # stopping twice is harmless


def test_worker_batch_size_constant_is_sane() -> None:
    assert 1 <= auction_worker.BATCH_SIZE <= 500
