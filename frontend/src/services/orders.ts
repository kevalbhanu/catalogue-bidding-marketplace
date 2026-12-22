import type {
  AuctionPurchaseStatus,
  Cart,
  Order,
  PaymentOutcome,
} from '../types/orders'
import type { Page } from '../types/catalogue'
import { api } from './api'

// The shared Axios client adds the CSRF header. Requests carry only product ids and
// quantities: prices, totals, identities and states are decided by the server.

export async function fetchCart(): Promise<Cart> {
  return (await api.get<Cart>('/cart')).data
}

export async function addToCart(productId: string, quantity: number): Promise<Cart> {
  return (await api.post<Cart>('/cart/items', { product_id: productId, quantity })).data
}

export async function updateCartItem(itemId: string, quantity: number): Promise<Cart> {
  return (await api.patch<Cart>(`/cart/items/${itemId}`, { quantity })).data
}

export async function removeCartItem(itemId: string): Promise<Cart> {
  return (await api.delete<Cart>(`/cart/items/${itemId}`)).data
}

export async function clearCart(): Promise<Cart> {
  return (await api.delete<Cart>('/cart')).data
}

// A key per attempt makes a retried submit return the original order.
const keyHeader = (key: string) => ({ headers: { 'Idempotency-Key': key } })

export async function checkout(key: string): Promise<Order> {
  return (await api.post<Order>('/checkout', undefined, keyHeader(key))).data
}

export async function buyNow(
  productId: string,
  quantity: number,
  key: string,
): Promise<Order> {
  return (
    await api.post<Order>(
      '/checkout/buy-now',
      { product_id: productId, quantity },
      keyHeader(key),
    )
  ).data
}

export async function fetchAuctionPurchase(
  productId: string,
): Promise<AuctionPurchaseStatus> {
  return (await api.get<AuctionPurchaseStatus>(`/checkout/auctions/${productId}`)).data
}

export async function purchaseAuction(productId: string): Promise<Order> {
  return (await api.post<Order>(`/checkout/auctions/${productId}`)).data
}

export async function fetchOrders(page: number): Promise<Page<Order>> {
  return (await api.get<Page<Order>>('/orders', { params: { page, page_size: 10 } })).data
}

export async function fetchOrder(orderId: string): Promise<Order> {
  return (await api.get<Order>(`/orders/${orderId}`)).data
}

export async function payOrder(
  order: Order,
  simulate: PaymentOutcome,
): Promise<Order> {
  // The amount and currency are echoed so the server can verify them against the order.
  return (
    await api.post<Order>(`/orders/${order.id}/pay`, {
      amount: order.total_amount,
      currency: order.currency,
      simulate,
    })
  ).data
}

export async function cancelOrder(orderId: string): Promise<Order> {
  return (await api.post<Order>(`/orders/${orderId}/cancel`)).data
}
