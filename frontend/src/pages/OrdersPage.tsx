import { useState } from 'react'
import { Link } from 'react-router-dom'

import { OrderStatusBadge } from '../components/OrderStatusBadge'
import { Pagination } from '../components/Pagination'
import { useOrders } from '../hooks/useOrders'
import { errorMessage, formatDateTime, formatMoney } from '../utils/format'

export function OrdersPage() {
  const [page, setPage] = useState(1)
  const { data, isPending, isError, error } = useOrders(page)

  if (isPending) return <p role="status">Loading your orders…</p>
  if (isError) {
    return (
      <p className="field-error" role="alert">
        {errorMessage(error)}
      </p>
    )
  }
  if (data.total === 0) {
    return (
      <section className="notice">
        <h1>No orders yet</h1>
        <Link to="/products" className="btn btn-primary">
          Browse the catalogue
        </Link>
      </section>
    )
  }
  return (
    <section className="page">
      <h1>Your orders</h1>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Order</th>
              <th>Placed</th>
              <th>Items</th>
              <th>Total</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((order) => (
              <tr key={order.id}>
                <td>
                  <Link to={`/orders/${order.id}`}>{order.order_number}</Link>
                </td>
                <td>{formatDateTime(order.created_at)}</td>
                <td>{order.items.map((item) => item.product_title_snapshot).join(', ')}</td>
                <td>{formatMoney(order.total_amount, order.currency)}</td>
                <td>
                  <OrderStatusBadge status={order.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} totalPages={data.total_pages} onChange={setPage} />
    </section>
  )
}
