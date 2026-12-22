import type { OrderStatus } from '../types/orders'

const LABEL: Record<OrderStatus, string> = {
  PENDING_PAYMENT: 'Awaiting payment',
  CONFIRMED: 'Confirmed',
  CANCELLED: 'Cancelled',
}

export function OrderStatusBadge({ status }: { status: OrderStatus }) {
  return (
    <span className={`badge order-${status.toLowerCase().replace('_', '-')}`}>
      {LABEL[status]}
    </span>
  )
}
