import { ArrowLeft } from 'lucide-react'
import { isAxiosError } from 'axios'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { OrderStatusBadge } from '../components/OrderStatusBadge'
import { useCancelOrder, useOrder, usePayOrder } from '../hooks/useOrders'
import type { Order, PaymentOutcome } from '../types/orders'
import { errorMessage, formatDateTime, formatMoney } from '../utils/format'

function PaymentPanel({ order }: { order: Order }) {
  const pay = usePayOrder()
  const cancel = useCancelOrder()
  const [simulate, setSimulate] = useState<PaymentOutcome>('SUCCESS')
  const busy = pay.isPending || cancel.isPending
  const error = pay.error ?? cancel.error
  return (
    <section className="auction-panel" aria-label="Payment">
      <h2>Payment</h2>
      <p className="muted">
        This is a simulated payment. No card details are collected and no money moves.
      </p>
      <fieldset className="field">
        <legend>Simulated outcome</legend>
        <label className="inline">
          <input
            type="radio"
            name="simulate"
            checked={simulate === 'SUCCESS'}
            onChange={() => setSimulate('SUCCESS')}
          />
          Payment succeeds
        </label>
        <label className="inline">
          <input
            type="radio"
            name="simulate"
            checked={simulate === 'FAILURE'}
            onChange={() => setSimulate('FAILURE')}
          />
          Payment fails
        </label>
      </fieldset>
      {error && (
        <p className="field-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      <div className="form-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => pay.mutate({ order, simulate })}
        >
          Pay {formatMoney(order.total_amount, order.currency)}
        </button>
        <button
          type="button"
          className="btn btn-danger"
          disabled={busy}
          onClick={() => cancel.mutate(order.id)}
        >
          Cancel order
        </button>
      </div>
    </section>
  )
}

function Outcome({ order }: { order: Order }) {
  if (order.status === 'CONFIRMED') {
    return (
      <p className="notice notice-ok" role="status">
        Payment received. Your order is confirmed.
      </p>
    )
  }
  if (order.status === 'CANCELLED') {
    return (
      <p className="notice notice-error" role="status">
        {order.payment_status === 'FAILED'
          ? 'The payment failed, so this order was cancelled and the items were released.'
          : 'This order was cancelled and the items were released.'}
      </p>
    )
  }
  return null
}

export function OrderDetailPage() {
  const { orderId } = useParams()
  const { data: order, isPending, isError, error } = useOrder(orderId)

  if (isPending) return <p role="status">Loading order…</p>
  if (isError) {
    const missing = isAxiosError(error) && error.response?.status === 404
    return (
      <section className="notice notice-error" role="alert">
        <h1>{missing ? 'Order not found' : 'Something went wrong'}</h1>
        <p>{missing ? 'This order does not exist.' : errorMessage(error)}</p>
        <Link to="/orders" className="btn">
          Back to orders
        </Link>
      </section>
    )
  }
  return (
    <section className="page narrow">
      <Link to="/orders" className="back-link">
        <ArrowLeft size={16} aria-hidden /> All orders
      </Link>
      <div className="page-header">
        <h1>{order.order_number}</h1>
        <OrderStatusBadge status={order.status} />
      </div>
      <p className="muted">
        Placed {formatDateTime(order.created_at)}
        {order.paid_at && <> · Paid {formatDateTime(order.paid_at)}</>}
        {order.is_auction_order && <> · Auction purchase</>}
      </p>
      <Outcome order={order} />
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Item</th>
              <th>Qty</th>
              <th>Price</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {order.items.map((item) => (
              <tr key={item.id}>
                <td>
                  {item.product_id ? (
                    <Link to={`/products/${item.product_id}`}>{item.product_title_snapshot}</Link>
                  ) : (
                    item.product_title_snapshot
                  )}
                </td>
                <td>{item.quantity}</td>
                <td>{formatMoney(item.unit_price, item.currency)}</td>
                <td>{formatMoney(item.line_total, item.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <dl className="facts">
        <dt>Subtotal</dt>
        <dd>{formatMoney(order.subtotal, order.currency)}</dd>
        <dt>Total</dt>
        <dd>
          <strong>{formatMoney(order.total_amount, order.currency)}</strong>
        </dd>
        <dt>Payment</dt>
        <dd>{order.payment_status.toLowerCase()}</dd>
      </dl>
      {order.status === 'PENDING_PAYMENT' && <PaymentPanel order={order} />}
    </section>
  )
}
