import { useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { ShoppingCart, Zap } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'

import { useAuth } from '../hooks/useAuth'
import { useManagedProduct } from '../hooks/useCatalogue'
import { useAddToCart, useBuyNow } from '../hooks/useOrders'
import type { ProductDetail } from '../types/catalogue'
import { errorMessage } from '../utils/format'

/** Cart and Buy Now actions for a fixed-price listing. The server re-checks everything. */
export function PurchasePanel({ product }: { product: ProductDetail }) {
  const { user, isLoading } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [quantity, setQuantity] = useState(1)
  // One key per purchase attempt: reused while the outcome is unknown (network error,
  // double click), replaced when the request changes or the server gave a final answer.
  const attempt = useRef<{ key: string; signature: string } | null>(null)
  const addToCart = useAddToCart()
  const buyNow = useBuyNow()
  const isSellerOrAdmin = Boolean(
    user?.roles.some((role) => role === 'SELLER' || role === 'ADMIN'),
  )
  // The public API hides the seller id; owners are found through the owner-only endpoint.
  const managed = useManagedProduct(isSellerOrAdmin ? product.id : undefined)

  if (isLoading) return null
  if (product.stock < 1) return <p className="muted">This item is out of stock.</p>
  if (!user) {
    return (
      <p>
        <Link to="/login" state={{ from: location.pathname }} className="btn btn-primary">
          Sign in to buy
        </Link>
      </p>
    )
  }
  if (!user.roles.includes('BUYER')) {
    return <p className="muted">Only buyer accounts can purchase items.</p>
  }
  if (managed.data && managed.data.seller_id === user.id) {
    return <p className="muted">This is your own listing; you cannot buy it.</p>
  }

  const error = addToCart.error ?? buyNow.error
  const busy = addToCart.isPending || buyNow.isPending
  const valid = Number.isInteger(quantity) && quantity >= 1 && quantity <= product.stock

  return (
    <section className="purchase-panel" aria-label="Purchase">
      <div className="bid-form">
        <label className="field field-narrow">
          Quantity
          <input
            type="number"
            min={1}
            max={product.stock}
            value={quantity}
            onChange={(event) => setQuantity(Number(event.target.value))}
          />
        </label>
        <button
          type="button"
          className="btn"
          disabled={busy || !valid}
          onClick={() => {
            buyNow.reset()
            addToCart.mutate({ productId: product.id, quantity })
          }}
        >
          <ShoppingCart size={16} aria-hidden /> Add to cart
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || !valid}
          onClick={() => {
            addToCart.reset()
            const signature = `${product.id}:${quantity}`
            if (attempt.current?.signature !== signature) {
              attempt.current = { key: crypto.randomUUID(), signature }
            }
            buyNow.mutate(
              { productId: product.id, quantity, key: attempt.current.key },
              {
                onError: (error) => {
                  if (isAxiosError(error) && error.response) attempt.current = null
                },
                onSuccess: (order) => {
                  attempt.current = null
                  void queryClient.invalidateQueries({ queryKey: ['product', product.id] })
                  navigate(`/orders/${order.id}`)
                },
              },
            )
          }}
        >
          <Zap size={16} aria-hidden /> Buy now
        </button>
      </div>
      {!valid && (
        <p className="field-error" role="alert">
          Choose a quantity between 1 and {product.stock}.
        </p>
      )}
      {error && (
        <p className="field-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      {addToCart.isSuccess && (
        <p className="notice notice-ok" role="status">
          Added to your cart. <Link to="/cart">View cart</Link>
        </p>
      )}
    </section>
  )
}
