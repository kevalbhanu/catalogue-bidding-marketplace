import type {
  ListingType,
  ManagedProduct,
  ProductInput,
} from '../types/catalogue'
import { fromLocalInput, toLocalInput } from './format'

/** Form state: everything is a string, exactly as typed into the inputs. */
export interface FormValues {
  title: string
  description: string
  category_id: string
  listing_type: ListingType
  price: string
  starting_price: string
  reserve_price: string
  buy_now_price: string
  stock: string
  auction_start_at: string // datetime-local value
  auction_end_at: string
  specs: { key: string; value: string }[]
}

export type FormErrors = Partial<Record<keyof FormValues, string>>

export const EMPTY_VALUES: FormValues = {
  title: '',
  description: '',
  category_id: '',
  listing_type: 'FIXED_PRICE',
  price: '',
  starting_price: '',
  reserve_price: '',
  buy_now_price: '',
  stock: '1',
  auction_start_at: '',
  auction_end_at: '',
  specs: [],
}

export function valuesFromProduct(product: ManagedProduct): FormValues {
  return {
    title: product.title,
    description: product.description,
    category_id: product.category.id,
    listing_type: product.listing_type,
    price: product.price ?? '',
    starting_price: product.starting_price ?? '',
    reserve_price: product.reserve_price ?? '',
    buy_now_price: product.buy_now_price ?? '',
    stock: String(product.stock),
    auction_start_at: toLocalInput(product.auction_start_at),
    auction_end_at: toLocalInput(product.auction_end_at),
    specs: Object.entries(product.specifications ?? {}).map(([key, value]) => ({
      key,
      value: String(value),
    })),
  }
}

const MONEY = /^\d{1,10}(\.\d{1,2})?$/

function moneyError(value: string, label: string, allowZero = false): string {
  if (!MONEY.test(value)) return `${label} must be a number with at most 2 decimals`
  if (!allowZero && Number(value) <= 0) return `${label} must be greater than zero`
  return ''
}

/** Mirrors the backend rules for fast feedback; the API remains authoritative. */
/** `savedStock`: the stock stored when editing; an untouched value (even 0) is allowed. */
export function validate(
  values: FormValues,
  publish: boolean,
  savedStock?: number,
): FormErrors {
  const errors: FormErrors = {}
  const title = values.title.trim()
  if (!title) errors.title = 'Title is required'
  else if (title.length > 200) errors.title = 'Title must be at most 200 characters'
  if (!values.description.trim()) errors.description = 'Description is required'
  if (!values.category_id) errors.category_id = 'Choose a category'
  const untouched = !publish && values.stock === String(savedStock)
  if (!untouched && (!/^\d+$/.test(values.stock) || Number(values.stock) < 1)) {
    errors.stock = 'Stock must be a whole number of at least 1'
  }
  const keys = values.specs.map((spec) => spec.key.trim()).filter(Boolean)
  if (new Set(keys).size !== keys.length) {
    errors.specs = 'Specification names must be unique'
  } else if (values.specs.some((spec) => spec.value.trim() && !spec.key.trim())) {
    errors.specs = 'Every specification needs a name'
  }

  if (values.listing_type === 'FIXED_PRICE') {
    const message = moneyError(values.price, 'Price')
    if (message) errors.price = message
    return errors
  }

  const starting = moneyError(values.starting_price, 'Starting price')
  if (starting) errors.starting_price = starting
  const startingValue = Number(values.starting_price)
  if (values.reserve_price) {
    const message = moneyError(values.reserve_price, 'Reserve price', true)
    if (message) errors.reserve_price = message
    else if (!starting && Number(values.reserve_price) < startingValue) {
      errors.reserve_price = 'Reserve price must not be below the starting price'
    }
  }
  if (values.buy_now_price) {
    const message = moneyError(values.buy_now_price, 'Buy-now price')
    if (message) errors.buy_now_price = message
    else if (!starting && Number(values.buy_now_price) <= startingValue) {
      errors.buy_now_price = 'Buy-now price must be above the starting price'
    }
  }
  if (!values.auction_start_at) errors.auction_start_at = 'Start time is required'
  if (!values.auction_end_at) errors.auction_end_at = 'End time is required'
  if (values.auction_start_at && values.auction_end_at) {
    const start = new Date(values.auction_start_at).getTime()
    const end = new Date(values.auction_end_at).getTime()
    if (end <= start) errors.auction_end_at = 'End time must be after the start time'
    else if (publish && end <= Date.now()) {
      errors.auction_end_at = 'An auction must end in the future to be published'
    }
  }
  return errors
}

/** Always sends every listing field so switching listing type clears the others. */
export function toInput(values: FormValues): ProductInput {
  const auction = values.listing_type === 'AUCTION'
  const specs = Object.fromEntries(
    values.specs
      .filter((spec) => spec.key.trim())
      .map((spec) => [spec.key.trim(), spec.value.trim()]),
  )
  return {
    title: values.title.trim(),
    description: values.description.trim(),
    category_id: values.category_id,
    specifications: Object.keys(specs).length ? specs : null,
    listing_type: values.listing_type,
    price: auction ? null : values.price,
    starting_price: auction ? values.starting_price : null,
    reserve_price: auction ? values.reserve_price || null : null,
    buy_now_price: auction ? values.buy_now_price || null : null,
    stock: Number(values.stock),
    auction_start_at: auction ? fromLocalInput(values.auction_start_at) : null,
    auction_end_at: auction ? fromLocalInput(values.auction_end_at) : null,
  }
}
