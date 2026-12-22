import { Trophy } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { useAuth } from '../hooks/useAuth'
import { useAuctionPurchase, useIsBuyer, usePurchaseAuction } from '../hooks/useOrders'
import { errorMessage, formatMoney } from '../utils/format'

/** Shown on a settled auction. The server tells us whether *this* user is the winner. */
export function WinnerCheckout({ productId }: { productId: string }) {
  const { user } = useAuth()
  const isBuyer = useIsBuyer()
  const navigate = useNavigate()
  const status = useAuctionPurchase(productId, isBuyer && Boolean(user))
  const purchase = usePurchaseAuction(productId)

  if (!status.data) return null
  const { eligible, amount, currency, order_id: orderId } = status.data
  if (orderId) {
    return (
      <p className="notice notice-ok" role="status">
        <Trophy size={16} aria-hidden /> You won this auction.{' '}
        <Link to={`/orders/${orderId}`}>View your order</Link>
      </p>
    )
  }
  if (!eligible) return null // not the winner (or nothing to buy): show nothing
  return (
    <section className="notice notice-ok" aria-label="Complete your purchase">
      <p>
        <Trophy size={16} aria-hidden /> You won this auction with a bid of{' '}
        <strong>{formatMoney(amount, currency ?? 'INR')}</strong>.
      </p>
      <button
        type="button"
        className="btn btn-primary"
        disabled={purchase.isPending}
        onClick={() =>
          purchase.mutate(undefined, {
            onSuccess: (order) => navigate(`/orders/${order.id}`),
          })
        }
      >
        Complete purchase
      </button>
      {purchase.isError && (
        <p className="field-error" role="alert">
          {errorMessage(purchase.error)}
        </p>
      )}
    </section>
  )
}
