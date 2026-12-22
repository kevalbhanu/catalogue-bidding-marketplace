import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.db.base import utcnow
from app.models import MockPayment, OrderStatus, PaymentStatus, User
from app.repositories import order_repository as repo
from app.schemas.order import OrderOut, PaymentRequest
from app.services import order_service
from app.services.payment_provider import provider


async def pay_order(
    session: AsyncSession, buyer: User, order_id: uuid.UUID, data: PaymentRequest
) -> OrderOut:
    """Run the simulated payment for the buyer's own PENDING_PAYMENT order.

    The order row is locked, so two concurrent requests cannot both pass the status
    check: the second one sees the final state and is refused without side effects.
    """
    order = await repo.lock_order(session, order_id, buyer.id)
    if order is None:
        raise NotFoundError("Order not found")
    if order.status is not OrderStatus.PENDING_PAYMENT:
        raise ConflictError("This order is not awaiting payment")
    if data.currency != order.currency:
        raise DomainValidationError("Payment currency does not match the order")
    if data.amount != order.total_amount:
        raise DomainValidationError("Payment amount does not match the order total")

    result = provider.charge(
        amount=order.total_amount, currency=order.currency, simulate=data.simulate
    )
    await repo.add_payment(
        session,
        MockPayment(
            order_id=order.id,
            provider_reference=result.reference,
            amount=order.total_amount,
            currency=order.currency,
            status=PaymentStatus.SUCCEEDED
            if result.succeeded
            else PaymentStatus.FAILED,
        ),
    )
    if result.succeeded:
        order.status = OrderStatus.CONFIRMED
        order.payment_status = PaymentStatus.SUCCEEDED
        order.paid_at = utcnow()
    else:
        order.status = OrderStatus.CANCELLED
        order.payment_status = PaymentStatus.FAILED
        await order_service.release_stock(session, order)
    await session.commit()
    return OrderOut.model_validate(order)
