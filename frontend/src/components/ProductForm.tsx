import { Plus, X } from 'lucide-react'
import { useState, type FormEvent } from 'react'

import { ACCEPTED_IMAGES, ImageManager, MAX_IMAGE_BYTES } from './ImageManager'
import type {
  Category,
  CategoryRef,
  ManagedProduct,
  ProductInput,
  ProductStatus,
} from '../types/catalogue'
import {
  EMPTY_VALUES,
  toInput,
  validate,
  valuesFromProduct,
  type FormErrors,
  type FormValues,
} from '../utils/productForm'

/** What the seller asked for: keep the current status, publish, or restore to draft. */
export type SubmitIntent = 'save' | 'publish' | 'restore'

interface Props {
  product?: ManagedProduct
  categories: Category[]
  pending: boolean
  onSubmit: (input: ProductInput, intent: SubmitIntent, files: File[]) => void
}

function FieldError({ message }: { message?: string }) {
  return message ? (
    <span className="field-error" role="alert">
      {message}
    </span>
  ) : null
}

interface MoneyFieldProps {
  label: string
  value: string
  error?: string
  onChange: (value: string) => void
}

function MoneyField({ label, value, error, onChange }: MoneyFieldProps) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        inputMode="decimal"
        placeholder="0.00"
        value={value}
        aria-invalid={error ? true : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      <FieldError message={error} />
    </label>
  )
}

export function ProductForm({ product, categories, pending, onSubmit }: Props) {
  const [values, setValues] = useState<FormValues>(
    product ? valuesFromProduct(product) : EMPTY_VALUES,
  )
  const [errors, setErrors] = useState<FormErrors>({})
  const [files, setFiles] = useState<File[]>([])
  const [fileError, setFileError] = useState('')
  const status: ProductStatus = product?.status ?? 'DRAFT'
  const auction = values.listing_type === 'AUCTION'

  // An inactive category stays selectable only for a product that already uses it.
  const options: CategoryRef[] =
    product && !categories.some((c) => c.id === product.category.id)
      ? [product.category, ...categories]
      : categories

  function set<K extends keyof FormValues>(key: K, value: FormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }))
  }

  function setSpec(index: number, patch: Partial<{ key: string; value: string }>) {
    set(
      'specs',
      values.specs.map((item, i) => (i === index ? { ...item, ...patch } : item)),
    )
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const submitter = (event.nativeEvent as SubmitEvent)
      .submitter as HTMLButtonElement | null
    const intent = (submitter?.value as SubmitIntent | undefined) ?? 'save'
    const found = validate(values, intent === 'publish', product?.stock)
    setErrors(found)
    if (Object.keys(found).length > 0) {
      requestAnimationFrame(() =>
        document.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
      )
      return
    }
    const input = toInput(values)
    // Orders change stock behind the form's back: send it only when the seller edited
    // it, together with the value they saw, so the server can refuse a stale change.
    if (product) {
      if (values.stock === String(product.stock)) delete input.stock
      else input.expected_stock = product.stock
    }
    onSubmit(input, intent, files)
  }

  function pickFiles(list: FileList | null) {
    const chosen = Array.from(list ?? [])
    const big = chosen.find((file) => file.size > MAX_IMAGE_BYTES)
    setFileError(big ? `${big.name} is larger than 5 MB` : '')
    if (!big) setFiles(chosen)
  }

  const invalid = (key: keyof FormValues) => (errors[key] ? true : undefined)

  return (
    <form className="form" onSubmit={submit} noValidate>
      <label className="field">
        <span>Title</span>
        <input
          required
          maxLength={200}
          value={values.title}
          aria-invalid={invalid('title')}
          onChange={(event) => set('title', event.target.value)}
        />
        <FieldError message={errors.title} />
      </label>

      <label className="field">
        <span>Description</span>
        <textarea
          required
          rows={6}
          value={values.description}
          aria-invalid={invalid('description')}
          onChange={(event) => set('description', event.target.value)}
        />
        <FieldError message={errors.description} />
      </label>

      <div className="form-row">
        <label className="field">
          <span>Category</span>
          <select
            value={values.category_id}
            aria-invalid={invalid('category_id')}
            onChange={(event) => set('category_id', event.target.value)}
          >
            <option value="">Select a category…</option>
            {options.map((category) => (
              <option key={category.id} value={category.id}>
                {category.name}
              </option>
            ))}
          </select>
          <FieldError message={errors.category_id} />
        </label>
        <label className="field">
          <span>Stock</span>
          <input
            type="number"
            min="1"
            step="1"
            value={values.stock}
            aria-invalid={invalid('stock')}
            onChange={(event) => set('stock', event.target.value)}
          />
          <FieldError message={errors.stock} />
        </label>
      </div>

      <fieldset className="field">
        <legend>Listing type</legend>
        <label className="inline">
          <input
            type="radio"
            name="listing_type"
            checked={!auction}
            onChange={() => set('listing_type', 'FIXED_PRICE')}
          />
          Fixed price
        </label>
        <label className="inline">
          <input
            type="radio"
            name="listing_type"
            checked={auction}
            onChange={() => set('listing_type', 'AUCTION')}
          />
          Auction
        </label>
      </fieldset>

      {!auction && (
        <MoneyField
          label="Price (INR)"
          value={values.price}
          error={errors.price}
          onChange={(value) => set('price', value)}
        />
      )}

      {auction && (
        <>
          <div className="form-row">
            <MoneyField
              label="Starting price (INR)"
              value={values.starting_price}
              error={errors.starting_price}
              onChange={(value) => set('starting_price', value)}
            />
            <MoneyField
              label="Reserve price (optional)"
              value={values.reserve_price}
              error={errors.reserve_price}
              onChange={(value) => set('reserve_price', value)}
            />
            <MoneyField
              label="Buy-now price (optional)"
              value={values.buy_now_price}
              error={errors.buy_now_price}
              onChange={(value) => set('buy_now_price', value)}
            />
          </div>
          <div className="form-row">
            <label className="field">
              <span>Auction starts</span>
              <input
                type="datetime-local"
                value={values.auction_start_at}
                aria-invalid={invalid('auction_start_at')}
                onChange={(event) => set('auction_start_at', event.target.value)}
              />
              <FieldError message={errors.auction_start_at} />
            </label>
            <label className="field">
              <span>Auction ends</span>
              <input
                type="datetime-local"
                value={values.auction_end_at}
                aria-invalid={invalid('auction_end_at')}
                onChange={(event) => set('auction_end_at', event.target.value)}
              />
              <FieldError message={errors.auction_end_at} />
            </label>
          </div>
        </>
      )}

      <fieldset className="field">
        <legend>Specifications (optional)</legend>
        {values.specs.map((spec, index) => (
          <div className="spec-row" key={index}>
            <input
              aria-label={`Specification ${index + 1} name`}
              placeholder="Name"
              maxLength={100}
              value={spec.key}
              onChange={(event) => setSpec(index, { key: event.target.value })}
            />
            <input
              aria-label={`Specification ${index + 1} value`}
              placeholder="Value"
              maxLength={500}
              value={spec.value}
              onChange={(event) => setSpec(index, { value: event.target.value })}
            />
            <button
              type="button"
              className="btn"
              aria-label={`Remove specification ${index + 1}`}
              onClick={() =>
                set('specs', values.specs.filter((_, i) => i !== index))
              }
            >
              <X size={14} aria-hidden />
            </button>
          </div>
        ))}
        <button
          type="button"
          className="btn"
          disabled={values.specs.length >= 30}
          onClick={() => set('specs', [...values.specs, { key: '', value: '' }])}
        >
          <Plus size={14} aria-hidden /> Add specification
        </button>
        <FieldError message={errors.specs} />
      </fieldset>

      {product ? (
        <ImageManager productId={product.id} images={product.images} />
      ) : (
        <label className="field">
          <span>Images (uploaded when you save)</span>
          <input
            type="file"
            accept={ACCEPTED_IMAGES}
            multiple
            onChange={(event) => pickFiles(event.target.files)}
          />
          {files.length > 0 && <span className="muted">{files.length} selected</span>}
          <FieldError message={fileError} />
        </label>
      )}

      <div className="form-actions">
        {status === 'ARCHIVED' ? (
          <>
            <button type="submit" value="save" className="btn" disabled={pending}>
              Save changes
            </button>
            <button
              type="submit"
              value="restore"
              className="btn btn-primary"
              disabled={pending}
            >
              Restore as draft
            </button>
          </>
        ) : (
          <>
            <button type="submit" value="save" className="btn" disabled={pending}>
              {pending ? 'Saving…' : status === 'ACTIVE' ? 'Save changes' : 'Save draft'}
            </button>
            {status === 'DRAFT' && (
              <button
                type="submit"
                value="publish"
                className="btn btn-primary"
                disabled={pending}
              >
                Publish
              </button>
            )}
          </>
        )}
      </div>
    </form>
  )
}
