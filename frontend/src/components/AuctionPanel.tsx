import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { Clock, Gavel, RefreshCw, Wifi, WifiOff } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { useAuth } from '../hooks/useAuth'
import { WinnerCheckout } from './WinnerCheckout'
import { useAuction, useAuctionEvents, useBids, useNow } from '../hooks/useAuction'
import { catalogueKeys, useManagedProduct } from '../hooks/useCatalogue'
import { placeBid } from '../services/auction'
import type { AuctionInfo } from '../types/auction'
import {
  countdown,
  errorMessage,
  formatDateTime,
  formatMoney,
  toPaise,
} from '../utils/format'
import { Pagination } from './Pagination'

const STATUS_LABEL = {
  SCHEDULED: 'Scheduled',
  LIVE: 'Live',
  ENDED: 'Ended',
  SETTLED: 'Settled',
} as const

function bidError(error: unknown, currency: string): string {
  if (isAxiosError(error)) {
    const data = error.response?.data as { minimum_bid?: string } | undefined
    if (data?.minimum_bid) {
      return `Your bid is too low. The minimum bid is ${formatMoney(data.minimum_bid, currency)}.`
    }
  }
  return errorMessage(error)
}

function Result({ auction }: { auction: AuctionInfo }) {
  if (auction.status === 'ENDED') {
    return <p className="notice notice-ok">Bidding has closed. Settling the result…</p>
  }
  if (auction.status !== 'SETTLED') return null
  const text =
    auction.outcome === 'SOLD' && auction.winner
      ? `Sold to ${auction.winner.name} for ${formatMoney(auction.winner.amount, auction.currency)}.`
      : auction.outcome === 'RESERVE_NOT_MET'
        ? 'The auction ended without a sale: the reserve price was not met.'
        : 'The auction ended without any bids.'
  return (
    <p className="notice notice-ok" role="status">
      {text}
    </p>
  )
}

function BidForm({ auction, productId }: { auction: AuctionInfo; productId: string }) {
  const { user, isLoading } = useAuth()
  const location = useLocation()
  const queryClient = useQueryClient()
  const [amount, setAmount] = useState('')
  const [fieldError, setFieldError] = useState('')
  const isSellerOrAdmin = Boolean(
    user?.roles.some((role) => role === 'SELLER' || role === 'ADMIN'),
  )
  // The public API hides the seller's id, so owners are detected through the
  // owner-only endpoint (404 for everyone else). The server enforces the rule anyway.
  const managed = useManagedProduct(isSellerOrAdmin ? productId : undefined)
  const mutation = useMutation({
    mutationFn: (value: string) => placeBid(productId, value),
    onSuccess: () => setAmount(''),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.auction(productId) })
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.bids(productId) })
    },
  })

  if (auction.status !== 'LIVE') return null
  if (isLoading) return null
  if (!user) {
    return (
      <p>
        <Link to="/login" state={{ from: location.pathname }} className="btn btn-primary">
          Sign in to place a bid
        </Link>
      </p>
    )
  }
  if (!user.roles.includes('BUYER')) {
    return <p className="muted">Only buyer accounts can place bids.</p>
  }
  if (managed.data && managed.data.seller_id === user.id) {
    return <p className="muted">This is your own listing; you cannot bid on it.</p>
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (mutation.isPending) return
    mutation.reset()
    const paise = toPaise(amount)
    if (paise === null || paise <= 0) {
      setFieldError('Enter an amount in rupees, with at most two decimals.')
      return
    }
    const minimum = toPaise(auction.minimum_next_bid)
    if (minimum !== null && paise < minimum) {
      setFieldError(`The minimum bid is ${formatMoney(auction.minimum_next_bid, auction.currency)}.`)
      return
    }
    setFieldError('')
    mutation.mutate(amount.trim())
  }

  return (
    <form className="bid-form" onSubmit={submit} noValidate>
      <label className="field">
        <span>Your bid (INR)</span>
        <input
          inputMode="decimal"
          autoComplete="off"
          placeholder={auction.minimum_next_bid}
          value={amount}
          aria-invalid={Boolean(fieldError)}
          onChange={(event) => setAmount(event.target.value)}
        />
      </label>
      <button type="submit" className="btn btn-primary" disabled={mutation.isPending}>
        <Gavel size={16} aria-hidden /> {mutation.isPending ? 'Placing…' : 'Place bid'}
      </button>
      <p className="muted bid-hint">Minimum bid: {formatMoney(auction.minimum_next_bid, auction.currency)}</p>
      {(fieldError || mutation.isError) && (
        <p className="field-error" role="alert">
          {fieldError || bidError(mutation.error, auction.currency)}
        </p>
      )}
      {mutation.isSuccess && (
        <p className="notice notice-ok" role="status">
          Bid placed
          {mutation.data.extended ? ' — the auction end time was extended.' : '.'}
        </p>
      )}
    </form>
  )
}

function BidHistory({ productId, currency }: { productId: string; currency: string }) {
  const [page, setPage] = useState(1)
  const { data, isPending, isError } = useBids(productId, page)
  if (isPending) return <p role="status">Loading bids…</p>
  if (isError) return <p className="field-error">Could not load the bid history.</p>
  if (data.total === 0) return <p className="muted">No bids yet.</p>
  return (
    <>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Bidder</th>
              <th>Amount</th>
              <th>Time</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((bid) => (
              <tr key={bid.id}>
                <td>{bid.bidder_name}</td>
                <td>{formatMoney(bid.amount, currency)}</td>
                <td>{formatDateTime(bid.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={data.page} totalPages={data.total_pages} onChange={setPage} />
    </>
  )
}

export function AuctionPanel({ productId }: { productId: string }) {
  const { data: auction, isPending, isError, error, refetch, isFetching } = useAuction(productId)
  const live = useAuctionEvents(productId)
  const now = useNow()

  const endAt = auction ? new Date(auction.auction_end_at).getTime() : 0
  const startAt = auction ? new Date(auction.auction_start_at).getTime() : 0
  const status = auction?.status
  // When the clock passes a boundary, ask the server what really happened.
  const boundaryPassed =
    (status === 'LIVE' && now >= endAt) || (status === 'SCHEDULED' && now >= startAt)
  useEffect(() => {
    if (boundaryPassed) void refetch()
  }, [boundaryPassed, endAt, startAt, refetch])

  if (isPending) return <p role="status">Loading auction…</p>
  if (isError) {
    return (
      <p className="field-error" role="alert">
        {errorMessage(error)}
      </p>
    )
  }

  const remaining =
    auction.status === 'SCHEDULED' ? startAt - now : endAt - now
  return (
    <section className="auction-panel" aria-label="Auction">
      <div className="auction-head">
        <span className={`badge badge-auction status-${auction.status.toLowerCase()}`}>
          <Gavel size={14} aria-hidden /> {STATUS_LABEL[auction.status]}
        </span>
        <span className="muted live-indicator" title="Live updates over Server-Sent Events">
          {live ? <Wifi size={14} aria-hidden /> : <WifiOff size={14} aria-hidden />}
          {live ? 'Live updates on' : 'Live updates paused'}
        </span>
        <button
          type="button"
          className="btn"
          onClick={() => void refetch()}
          disabled={isFetching}
          aria-label="Refresh auction"
        >
          <RefreshCw size={14} aria-hidden /> Refresh
        </button>
      </div>
      <p className="price price-large">
        <small>{auction.bid_count ? 'Current bid ' : 'Current price '}</small>
        {formatMoney(auction.current_price, auction.currency)}
      </p>
      {(auction.status === 'LIVE' || auction.status === 'SCHEDULED') && (
        <p className="countdown" aria-live="off">
          <Clock size={16} aria-hidden />{' '}
          {auction.status === 'SCHEDULED' ? 'Starts in ' : 'Ends in '}
          <strong>{countdown(remaining)}</strong>
        </p>
      )}
      <dl className="facts">
        <dt>Starting price</dt>
        <dd>{formatMoney(auction.starting_price, auction.currency)}</dd>
        <dt>Minimum next bid</dt>
        <dd>{formatMoney(auction.minimum_next_bid, auction.currency)}</dd>
        <dt>Bids</dt>
        <dd>{auction.bid_count}</dd>
        <dt>Reserve</dt>
        <dd>{auction.has_reserve_price ? 'Reserve price applies' : 'No reserve'}</dd>
        {auction.buy_now_price && (
          <>
            <dt>Buy now price</dt>
            <dd>{formatMoney(auction.buy_now_price, auction.currency)}</dd>
          </>
        )}
        <dt>Starts</dt>
        <dd>{formatDateTime(auction.auction_start_at)}</dd>
        <dt>Ends</dt>
        <dd>{formatDateTime(auction.auction_end_at)}</dd>
      </dl>
      <Result auction={auction} />
      {auction.status === 'SETTLED' && <WinnerCheckout productId={productId} />}
      <BidForm auction={auction} productId={productId} />
      <h2>Bid history</h2>
      <BidHistory productId={productId} currency={auction.currency} />
    </section>
  )
}
