import { CircleCheck, CircleX, LoaderCircle } from 'lucide-react'

import { useApiStatus, type ApiStatus } from '../hooks/useApiStatus'

const STATUS_VIEW: Record<ApiStatus, { label: string; className: string }> = {
  loading: { label: 'Checking…', className: 'badge badge-loading' },
  connected: { label: 'Connected', className: 'badge badge-ok' },
  disconnected: { label: 'Disconnected', className: 'badge badge-error' },
}

const STATUS_ICON: Record<ApiStatus, typeof CircleCheck> = {
  loading: LoaderCircle,
  connected: CircleCheck,
  disconnected: CircleX,
}

export function ApiStatusBadge() {
  const status = useApiStatus()
  const { label, className } = STATUS_VIEW[status]
  const Icon = STATUS_ICON[status]

  return (
    <span className={className} role="status">
      <Icon size={16} aria-hidden />
      API: {label}
    </span>
  )
}