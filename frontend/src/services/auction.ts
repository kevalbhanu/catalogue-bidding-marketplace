import type { AuctionInfo, Bid, BidAccepted } from '../types/auction'
import type { Page } from '../types/catalogue'
import { api } from './api'

export async function fetchAuction(productId: string): Promise<AuctionInfo> {
  const { data } = await api.get<AuctionInfo>(`/products/${productId}/auction`)
  return data
}

export async function fetchBids(productId: string, page: number): Promise<Page<Bid>> {
  const { data } = await api.get<Page<Bid>>(`/products/${productId}/bids`, {
    params: { page, page_size: 10 },
  })
  return data
}

// The shared Axios client adds the CSRF header; only the amount is sent.
export async function placeBid(productId: string, amount: string): Promise<BidAccepted> {
  const { data } = await api.post<BidAccepted>(`/products/${productId}/bids`, { amount })
  return data
}
