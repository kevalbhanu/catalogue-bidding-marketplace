import { useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useMemo, type ReactNode } from 'react'

import * as authApi from '../services/auth'
import type { User } from '../types/auth'
import { AuthContext, type AuthContextValue } from './auth-context'

const ME_KEY = ['me'] as const

// 401 simply means "signed out", so it resolves to null instead of an error.
async function fetchMe(): Promise<User | null> {
  try {
    return await authApi.fetchCurrentUser()
  } catch (error) {
    if (isAxiosError(error) && error.response?.status === 401) return null
    throw error
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const { data, isPending } = useQuery({
    queryKey: ME_KEY,
    queryFn: fetchMe,
    retry: false,
  })

  const value = useMemo<AuthContextValue>(
    () => ({
      user: data ?? null,
      isLoading: isPending,
      signIn: async (email, password) => {
        const user = await authApi.login(email, password)
        queryClient.setQueryData(ME_KEY, user)
      },
      signUp: async (fullName, email, password) => {
        await authApi.register(fullName, email, password)
        const user = await authApi.login(email, password)
        queryClient.setQueryData(ME_KEY, user)
      },
      signOut: async () => {
        await authApi.logout()
        queryClient.setQueryData(ME_KEY, null)
        queryClient.removeQueries({ queryKey: ['seller-products'] })
        queryClient.removeQueries({ queryKey: ['managed-product'] })
      },
    }),
    [data, isPending, queryClient],
  )

  return <AuthContext value={value}>{children}</AuthContext>
}
