import { useQuery } from '@tanstack/react-query'

import { fetchHealth } from '../services/health'

export type ApiStatus = 'loading' | 'connected' | 'disconnected'

const POLL_INTERVAL_MS = 30_000

export function useApiStatus(): ApiStatus {
  const { data, isError, isPending } = useQuery({
    queryKey: ['health'],
    queryFn: fetchHealth,
    refetchInterval: POLL_INTERVAL_MS,
    retry: false,
  })

  if (isPending) return 'loading'
  if (isError || data?.status !== 'healthy') return 'disconnected'
  return 'connected'
}