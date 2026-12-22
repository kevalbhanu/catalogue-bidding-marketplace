export type RoleName = 'BUYER' | 'SELLER' | 'ADMIN'

export interface User {
  id: string
  full_name: string
  email: string
  is_active: boolean
  roles: RoleName[]
  created_at: string
}

export interface CsrfResponse {
  csrf_token: string
}
