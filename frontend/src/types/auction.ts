export type AuctionStatus = 'SCHEDULED' | 'LIVE' | 'ENDED' | 'SETTLED'
export type AuctionOutcome = 'NOT_SETTLED' | 'SOLD' | 'NO_BIDS' | 'RESERVE_NOT_MET'

// Money arrives as decimal strings; the server decides every auction fact.
export interface AuctionInfo {
  product_id: string
  auction_id: string
  status: AuctionStatus
  currency: string
  starting_price: string
  current_price: string
  minimum_next_bid: string
  has_reserve_price: boolean
  buy_now_price: string | null
  auction_start_at: string
  auction_end_at: string
  bid_count: number
  outcome: AuctionOutcome
  winner: { name: string; amount: string } | null
  settled_at: string | null
}

export interface Bid {
  id: string
  amount: string
  bidder_name: string
  created_at: string
}

export interface BidAccepted {
  bid_id: string
  amount: string
  current_price: string
  currency: string
  bid_count: number
  auction_end_at: string
  status: AuctionStatus
  extended: boolean
}

export const AUCTION_EVENTS = [
  'auction_started',
  'bid_placed',
  'auction_extended',
  'auction_ended',
  'auction_settled',
] as const
