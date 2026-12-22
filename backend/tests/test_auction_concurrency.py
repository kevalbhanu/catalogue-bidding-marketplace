"""Genuine PostgreSQL concurrency: independent sessions/connections racing for one
auction. Row locks (`SELECT ... FOR UPDATE` on the product) must serialise them."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.models import Auction, AuctionStatus, Bid, Product, RoleName
from app.repositories import auction_repository as repo
from app.services import auction_service
from app.services.auction_service import BidTooLowError, place_bid
from tests.helpers import create_user, make_auction, make_category, sign_in

SETTINGS = get_settings()
INCREMENT = SETTINGS.auction_min_bid_increment


async def make_world(session_maker, **kwargs):
    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    return await make_auction(session_maker, seller.id, category.id, **kwargs)


async def assert_consistent(session_maker, product_id) -> list[Decimal]:
    """The invariants that must hold after any interleaving of bids."""
    async with session_maker() as session:
        auction = await session.scalar(
            select(Auction).where(Auction.product_id == product_id)
        )
        product = await session.get(Product, product_id)
        bids = list(
            await session.scalars(
                select(Bid).where(Bid.auction_id == auction.id).order_by(Bid.amount)
            )
        )
    amounts = [bid.amount for bid in bids]
    assert auction.bid_count == len(bids)
    assert auction.current_price == (amounts[-1] if amounts else product.starting_price)
    previous = product.starting_price
    for bid in bids:  # each accepted bid beat the one before it by the increment
        assert bid.amount >= previous + INCREMENT
        previous = bid.amount
    times = [bid.created_at for bid in bids]
    assert times == sorted(times)  # higher amounts were accepted later
    return amounts


@pytest.fixture
async def clients(client, session_maker):
    """Several independent signed-in HTTP clients, each with its own cookies."""
    made: list[AsyncClient] = []

    async def build(count: int):
        from app.main import app

        result = []
        for index in range(count):
            http = AsyncClient(
                transport=ASGITransport(app=app), base_url="http://localhost"
            )
            made.append(http)
            headers = await sign_in(
                http, session_maker, f"buyer{index}@example.com", (RoleName.BUYER,)
            )
            result.append((http, headers))
        return result

    yield build
    for http in made:
        await http.aclose()


async def post_bid(pair, product_id, amount):
    http, headers = pair
    return await http.post(
        f"/api/products/{product_id}/bids", json={"amount": amount}, headers=headers
    )


async def test_two_users_bid_the_same_amount_simultaneously(
    session_maker, clients
) -> None:
    product_id = await make_world(session_maker)
    a, b = await clients(2)
    responses = await asyncio.gather(
        post_bid(a, product_id, "150.00"), post_bid(b, product_id, "150.00")
    )
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert await assert_consistent(session_maker, product_id) == [Decimal("150.00")]


async def test_two_users_bid_different_amounts_simultaneously(
    session_maker, clients
) -> None:
    product_id = await make_world(session_maker)
    a, b = await clients(2)
    responses = await asyncio.gather(
        post_bid(a, product_id, "120.00"), post_bid(b, product_id, "110.00")
    )
    codes = [r.status_code for r in responses]
    assert codes[0] == 201  # the higher bid can never lose
    assert codes[1] in (201, 409)
    amounts = await assert_consistent(session_maker, product_id)
    assert amounts[-1] == Decimal("120.00")
    assert len(amounts) == codes.count(201)  # nothing accepted was lost or invented


async def test_many_bidders_race_and_invariants_hold(session_maker, clients) -> None:
    product_id = await make_world(session_maker)
    pairs = await clients(8)
    responses = await asyncio.gather(
        *(post_bid(pair, product_id, str(110 + 7 * i)) for i, pair in enumerate(pairs))
    )
    accepted = [r for r in responses if r.status_code == 201]
    assert {r.status_code for r in responses} <= {201, 409}
    amounts = await assert_consistent(session_maker, product_id)
    assert len(amounts) == len(accepted) >= 1
    assert amounts[-1] == Decimal(110 + 7 * 7)  # the highest bid always wins the race
    # Responses report a consistent running count: 1..n, no duplicates.
    assert sorted(r.json()["bid_count"] for r in accepted) == list(
        range(1, len(accepted) + 1)
    )


async def test_higher_bid_commits_while_lower_bid_waits_for_the_lock(
    session_maker,
) -> None:
    product_id = await make_world(session_maker)
    low = await create_user(session_maker, "low@example.com", (RoleName.BUYER,))
    high = await create_user(session_maker, "high@example.com", (RoleName.BUYER,))

    async def lower_bid():
        async with session_maker() as session:
            return await place_bid(session, SETTINGS, low, product_id, Decimal(110))

    async with session_maker() as holder:
        # The holder is "in the middle of" accepting a 150 bid: it owns the row lock.
        await repo.lock_product(holder, product_id)
        auction = await repo.lock_auction(holder, product_id)
        auction.current_price, auction.bid_count = Decimal("150.00"), 1
        await repo.add_bid(
            holder,
            Bid(auction_id=auction.id, bidder_id=high.id, amount=Decimal("150.00")),
        )
        waiting = asyncio.create_task(lower_bid())
        await asyncio.sleep(0.5)
        assert not waiting.done()  # genuinely blocked on the row lock
        await holder.commit()
    with pytest.raises(BidTooLowError) as error:
        await waiting
    assert error.value.extra["current_price"] == "150.00"  # judged on committed state
    assert await assert_consistent(session_maker, product_id) == [Decimal("150.00")]


async def test_bid_racing_settlement_is_rejected_after_settlement(
    session_maker,
) -> None:
    end = datetime.now(UTC) + timedelta(hours=1)
    product_id = await make_world(session_maker, end=end)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    async with session_maker() as session:  # one earlier bid, so there is a winner
        await place_bid(
            session,
            SETTINGS,
            buyer,
            product_id,
            Decimal(110),
            now=end - timedelta(hours=1),
        )
    late = await create_user(session_maker, "late@example.com", (RoleName.BUYER,))

    async def settle_task():
        async with session_maker() as session:
            return await auction_service.settle(
                session, product_id, now=end + timedelta(seconds=1)
            )

    async def bid_task():  # arrives (by its own clock) just before the end
        async with session_maker() as session:
            return await place_bid(
                session,
                SETTINGS,
                late,
                product_id,
                Decimal(500),
                now=end - timedelta(seconds=1),
            )

    async with session_maker() as holder:
        await repo.lock_product(holder, product_id)
        settling = asyncio.create_task(settle_task())  # queues first -> runs first
        await asyncio.sleep(0.3)
        bidding = asyncio.create_task(bid_task())
        await asyncio.sleep(0.3)
        assert not settling.done() and not bidding.done()
        await holder.rollback()
    assert await settling is True
    with pytest.raises(ConflictError, match="ended"):
        await bidding
    async with session_maker() as session:
        auction = await session.scalar(select(Auction))
    assert auction.status is AuctionStatus.SETTLED
    assert auction.winning_bid_amount == Decimal(
        "110.00"
    )  # the late bid changed nothing
    assert await assert_consistent(session_maker, product_id) == [Decimal("110.00")]


async def test_bid_racing_settlement_bid_first_extends_and_defers_settlement(
    session_maker,
) -> None:
    end = datetime.now(UTC) + timedelta(hours=1)
    product_id = await make_world(session_maker, end=end)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    # Re-read the DB-rounded end time.
    async with session_maker() as session:
        end = (await session.get(Product, product_id)).auction_end_at

    async def bid_task():  # inside the anti-snipe window -> extends the auction
        async with session_maker() as session:
            return await place_bid(
                session,
                SETTINGS,
                buyer,
                product_id,
                Decimal(110),
                now=end - timedelta(seconds=1),
            )

    async def settle_task():  # believes the auction just ended
        async with session_maker() as session:
            return await auction_service.settle(
                session, product_id, now=end + timedelta(seconds=1)
            )

    async with session_maker() as holder:
        await repo.lock_product(holder, product_id)
        bidding = asyncio.create_task(bid_task())
        await asyncio.sleep(0.3)
        settling = asyncio.create_task(settle_task())
        await asyncio.sleep(0.3)
        await holder.rollback()
    result = await bidding
    assert result.extended is True
    assert (
        await settling is False
    )  # re-checked under the lock: end moved, no settlement
    async with session_maker() as session:
        auction = await session.scalar(select(Auction))
        assert auction.status is not AuctionStatus.SETTLED
        assert auction.winner_user_id is None
    # Settlement later uses the latest committed end time.
    later = result.auction_end_at + timedelta(seconds=1)
    async with session_maker() as session:
        assert await auction_service.settle(session, product_id, now=later) is True
    async with session_maker() as session:
        auction = await session.scalar(select(Auction))
    assert auction.winner_user_id == buyer.id


async def test_failed_transaction_rolls_back_completely(
    session_maker, monkeypatch
) -> None:
    product_id = await make_world(session_maker)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    from sqlalchemy.ext.asyncio import AsyncSession

    async def boom(self):
        raise RuntimeError("database went away")

    async with session_maker() as session:
        monkeypatch.setattr(AsyncSession, "commit", boom)
        with pytest.raises(RuntimeError):
            await place_bid(session, SETTINGS, buyer, product_id, Decimal(150))
        monkeypatch.undo()
    assert await assert_consistent(session_maker, product_id) == []
    async with session_maker() as session:
        assert await session.scalar(select(func.count(Bid.id))) == 0
