import { Minus, Plus, ShoppingCart, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  useCart,
  useClearCart,
  useRemoveCartItem,
  useUpdateCartItem,
} from '../hooks/useOrders'
import { assetUrl, errorMessage, formatMoney } from '../utils/format'

export function CartPage() {
  const { data: cart, isPending, isError, error } = useCart()
  const update = useUpdateCartItem()
  const remove = useRemoveCartItem()
  const clear = useClearCart()
  const busy = update.isPending || remove.isPending || clear.isPending
  const actionError = update.error ?? remove.error ?? clear.error

  if (isPending) return <p role="status">Loading your cart…</p>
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
        <ShoppingCart size={40} aria-hidden />
        <h1>Your cart is empty</h1>
        <Link to="/products" className="btn btn-primary">
          Browse the catalogue
        </Link>
      </section>
    )
  }

  return (
    <section className="page">
      <div className="page-header">
        <h1>Your cart</h1>
        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => clear.mutate()}>
          <Trash2 size={16} aria-hidden /> Clear cart
        </button>
      </div>
      <p className="muted">
        Items are not reserved until you place an order. Prices and stock are checked again
        at checkout.
      </p>
      {actionError && (
        <p className="field-error" role="alert">
          {errorMessage(actionError)}
        </p>
      )}
      <ul className="cart-list">
        {cart.items.map((item) => {
          const image = assetUrl(item.image_url)
          return (
            <li key={item.id} className={item.available ? 'cart-line' : 'cart-line cart-line-bad'}>
              {image && <img src={image} alt="" className="cart-thumb" />}
              <div className="cart-info">
                <Link to={`/products/${item.product_id}`}>{item.title}</Link>
                <span className="muted">{formatMoney(item.unit_price, item.currency)} each</span>
                {item.issue && (
                  <span className="field-error" role="alert">
                    {item.issue}
                  </span>
                )}
              </div>
              <div className="cart-qty" role="group" aria-label={`Quantity of ${item.title}`}>
                <button
                  type="button"
                  className="btn"
                  aria-label="Decrease quantity"
                  disabled={busy || item.quantity <= 1}
                  onClick={() => update.mutate({ itemId: item.id, quantity: item.quantity - 1 })}
                >
                  <Minus size={14} aria-hidden />
                </button>
                <span aria-live="polite">{item.quantity}</span>
                <button
                  type="button"
                  className="btn"
                  aria-label="Increase quantity"
                  disabled={busy || item.quantity >= item.available_stock}
                  onClick={() => update.mutate({ itemId: item.id, quantity: item.quantity + 1 })}
                >
                  <Plus size={14} aria-hidden />
                </button>
              </div>
              <strong className="cart-total">{formatMoney(item.line_total, item.currency)}</strong>
              <button
                type="button"
                className="btn btn-danger"
                aria-label={`Remove ${item.title}`}
                disabled={busy}
                onClick={() => remove.mutate(item.id)}
              >
                <Trash2 size={16} aria-hidden />
              </button>
            </li>
          )
        })}
      </ul>
      <dl className="facts cart-summary">
        <dt>Subtotal</dt>
        <dd>{formatMoney(cart.subtotal, cart.currency)}</dd>
        <dt>Total</dt>
        <dd>
          <strong>{formatMoney(cart.total, cart.currency)}</strong>
        </dd>
      </dl>
      {cart.can_checkout ? (
        <Link to="/checkout" className="btn btn-primary">
          Proceed to checkout
        </Link>
      ) : (
        <p className="field-error" role="alert">
          Remove or fix the unavailable items to continue.
        </p>
      )}
    </section>
  )
}
