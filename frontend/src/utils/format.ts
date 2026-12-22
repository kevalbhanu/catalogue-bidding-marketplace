import { isAxiosError } from 'axios'

import { API_BASE_URL } from '../services/api'

const API_ORIGIN = API_BASE_URL.replace(/\/api\/?$/, '')

/** Stored image paths are relative ("/uploads/products/x.jpg"); prefix the API origin. */
export function assetUrl(path: string | null): string | null {
  return path ? `${API_ORIGIN}${path}` : null
}

// The API returns the currency (always INR today); en-IN gives lakh/crore grouping.
const formatters = new Map<string, Intl.NumberFormat>()

export function formatMoney(value: string | null, currency = 'INR'): string {
  if (value === null) return '—'
  let money = formatters.get(currency)
  if (!money) {
    money = new Intl.NumberFormat('en-IN', { style: 'currency', currency })
    formatters.set(currency, money)
  }
  return money.format(Number(value))
}

export function formatDateTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : '—'
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString()
}

export function timeLeft(iso: string, now = Date.now()): string {
  const ms = new Date(iso).getTime() - now
  if (ms <= 0) return 'Ended'
  const hours = Math.floor(ms / 3_600_000)
  if (hours < 1) return `${Math.max(1, Math.floor(ms / 60_000))}m left`
  if (hours < 48) return `${hours}h left`
  return `${Math.floor(hours / 24)}d left`
}

/** ISO instant -> value for <input type="datetime-local"> in the browser's timezone. */
export function toLocalInput(iso: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  const offset = date.getTimezoneOffset() * 60_000
  return new Date(date.getTime() - offset).toISOString().slice(0, 16)
}

/** <input type="datetime-local"> value -> ISO UTC instant the API requires. */
export function fromLocalInput(value: string): string | null {
  return value ? new Date(value).toISOString() : null
}

interface ValidationItem {
  loc: (string | number)[]
  msg: string
}

export function errorMessage(error: unknown): string {
  if (isAxiosError(error)) {
    if (!error.response) return 'Cannot reach the server. Is the API running?'
    const { status, data } = error.response as {
      status: number
      data?: { detail?: string | ValidationItem[] }
    }
    if (status === 401) return 'Your session has expired. Please sign in again.'
    if (status === 403 && data?.detail === 'CSRF validation failed') {
      return 'Security token missing or expired. Please sign in again.'
    }
    if (status === 403) return 'You do not have permission to do that.'
    const detail = data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((item) => `${item.loc.slice(1).join('.')}: ${item.msg}`)
        .join('; ')
    }
    return `Request failed (${status})`
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}

/** "2d 3h 04m 05s" style countdown; the server, not this, decides when bidding stops. */
export function countdown(ms: number): string {
  if (ms <= 0) return '0s'
  const total = Math.floor(ms / 1000)
  const days = Math.floor(total / 86_400)
  const hours = Math.floor((total % 86_400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const parts = [
    days ? `${days}d` : '',
    days || hours ? `${hours}h` : '',
    days || hours || minutes ? `${String(minutes).padStart(2, '0')}m` : '',
    `${String(seconds).padStart(2, '0')}s`,
  ]
  return parts.filter(Boolean).join(' ')
}

/** Rupees as whole paise from "123.45" typed text; null when not a valid amount. */
export function toPaise(value: string): number | null {
  const match = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(value.trim())
  return match ? Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0')) : null
}
