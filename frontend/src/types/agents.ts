export interface ProductCard {
  id: string
  title: string
  category: string
  listing_type: string
  price: string
  currency: string
  stock: number
  auction_status: string | null
  bid_count: number | null
}

export interface AgentSource {
  chunk_id: string
  source: string
  title: string
}

export interface ListingDraft {
  title: string | null
  description: string | null
  category_name: string | null
  listing_type: string | null
  price: string | null
  starting_price: string | null
  reserve_price: string | null
  buy_now_price: string | null
  stock: number | null
  auction_start_at: string | null
  auction_end_at: string | null
  specifications: Record<string, string>
}

export interface AgentReply {
  thread_id: string
  intent: string
  message: string
  warnings: string[]
  sources: AgentSource[]
  products?: ProductCard[]
  draft?: ListingDraft
  ready?: boolean
  missing?: string[]
  errors?: string[]
}

export interface ChatTurn {
  role: 'user' | 'assistant'
  text: string
  reply?: AgentReply
}
