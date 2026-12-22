import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { API_BASE_URL } from '../services/api'
import { fetchAuction, fetchBids } from '../services/auction'
import { AUCTION_EVENTS } from '../types/auction'
import { catalogueKeys } from './useCatalogue'

export function useAuction(productId: string) {
  return useQuery({
    queryKey: catalogueKeys.auction(productId),
    queryFn: () => fetchAuction(productId),
    retry: false,
  })
}

export function useBids(productId: string, page: number) {
  return useQuery({
    queryKey: [...catalogueKeys.bids(productId), page],
    queryFn: () => fetchBids(productId, page),
    placeholderData: keepPreviousData,
  })
}

/**
 * Subscribes to the auction's Server-Sent Events. Events never carry the truth: each
 * one just makes TanStack Query refetch the authoritative state, and so does every
 * (re)connection, which covers anything missed while disconnected. EventSource
 * reconnects by itself; we only report whether it is currently open.
 */
export function useAuctionEvents(productId: string): boolean {
  const queryClient = useQueryClient()
  const [live, setLive] = useState(false)

  useEffect(() => {
    const source = new EventSource(`${API_BASE_URL}/products/${productId}/auction/events`)
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.auction(productId) })
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.bids(productId) })
    }
    source.onopen = () => {
      setLive(true)
      refresh()
    }
    source.onerror = () => setLive(false)
    for (const name of AUCTION_EVENTS) source.addEventListener(name, refresh)
    return () => source.close() // product change or unmount: no duplicate connections
  }, [productId, queryClient])

  return live
}

/** Current time, ticking every second; the interval is cleared on unmount. */
export function useNow(intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(id)
  }, [intervalMs])
  return now
}
