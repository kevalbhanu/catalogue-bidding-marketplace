import axios from 'axios'

const DEFAULT_API_BASE_URL = 'http://localhost:8000/api'

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? DEFAULT_API_BASE_URL

export const api = axios.create({
  baseURL: API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  withCredentials: true,
})

const SAFE_METHODS = ['get', 'head', 'options']
const CSRF_COOKIE = 'csrf_token'
const CSRF_HEADER = 'X-CSRF-Token'

function readCookie(name: string): string | undefined {
  return document.cookie
    .split('; ')
    .find((entry) => entry.startsWith(`${name}=`))
    ?.slice(name.length + 1)
}

// The API signs a CSRF token into a readable cookie at login. Echo it in a header on
// every state-changing request (cookies are shared across ports on the same host).
api.interceptors.request.use((config) => {
  const method = (config.method ?? 'get').toLowerCase()
  const token = readCookie(CSRF_COOKIE)
  if (!SAFE_METHODS.includes(method) && token) {
    config.headers.set(CSRF_HEADER, decodeURIComponent(token))
  }
  return config
})
