export type OrderStatus = 'PENDING_PAYMENT' | 'CONFIRMED' | 'CANCELLED'
export type PaymentStatus = 'PENDING' | 'SUCCEEDED' | 'FAILED'

export interface CartLine {
  id: string
  product_id: string
  title: string
  image_url: string | null
  currency: string
  unit_price: string | null
  quantity: number
  line_total: string | null
  available_stock: number
  available: boolean
  issue: string | null
}

export interface Cart {
  items: CartLine[]
  item_count: number
  subtotal: string
  total: string
  currency: string
  can_checkout: boolean
}

export interface OrderItem {
  id: string
  product_id: string | null
  product_title_snapshot: string
  quantity: number
  unit_price: string
  line_total: string
  currency: string
}

export interface Order {
  id: string
  order_number: string
  status: OrderStatus
  payment_status: PaymentStatus
  subtotal: string
  total_amount: string
  currency: string
  is_auction_order: boolean
  created_at: string
  updated_at: string
  paid_at: string | null
  items: OrderItem[]
}

export interface AuctionPurchaseStatus {
  eligible: boolean
  reason: string | null
  amount: string | null
  currency: string | null
  order_id: string | null
}

export type PaymentOutcome = 'SUCCESS' | 'FAILURE'
