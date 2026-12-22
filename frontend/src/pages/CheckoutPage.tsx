import { useRef } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { useCart, useCheckout } from '../hooks/useOrders'
import { errorMessage, formatMoney } from '../utils/format'

/** Review step: placing the order reserves the stock; payment follows on the order page. */
export function CheckoutPage() {
  const { data: cart, isPending, isError, error } = useCart()
  const checkout = useCheckout()
  const navigate = useNavigate()
  const attemptKey = useRef(crypto.randomUUID()) // a double click replays, not duplicates

  if (isPending) return <p role="status">Loading…</p>
  if (isError) {
    return (
      <p className="field-error" role="alert">
        {errorMessage(error)}
      </p>
    )
  }
  if (cart.items.length === 0) {
    return (
      <section className="notice">
        <h1>Nothing to check out</h1>
        <Link to="/products" className="btn btn-primary">
          Browse the catalogue
        </Link>
      </section>
    )
  }

  return (
    <section className="page narrow">
      <h1>Review your order</h1>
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
            {cart.items.map((item) => (
              <tr key={item.id}>
                <td>
                  {item.title}
                  {item.issue && <div className="field-error">{item.issue}</div>}
                </td>
                <td>{item.quantity}</td>
                <td>{formatMoney(item.unit_price, item.currency)}</td>
                <td>{formatMoney(item.line_total, item.currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="price">
        Total: {formatMoney(cart.total, cart.currency)}
      </p>
      <p className="muted">
        Placing the order reserves the items. You pay on the next step (simulated payment —
        no real money or card details are used).
      </p>
      {checkout.isError && (
        <p className="field-error" role="alert">
          {errorMessage(checkout.error)}
        </p>
      )}
      <div className="form-actions">
        <Link to="/cart" className="btn">
          Back to cart
        </Link>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!cart.can_checkout || checkout.isPending}
          onClick={() =>
            checkout.mutate(attemptKey.current, {
              onSuccess: (order) => navigate(`/orders/${order.id}`, { replace: true }),
            })
          }
        >
          Place order
        </button>
      </div>
    </section>
  )
}
