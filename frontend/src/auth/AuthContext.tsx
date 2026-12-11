import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { api, ApiError } from '../api/client'
import type { Me } from '../api/types'

interface Session {
  token: string
  me: Me
}

interface AuthState {
  session: Session | null
  /** Message shown on the login screen after a sign-out (e.g. session expiry). */
  notice: string | null
  login: (email: string, password: string) => Promise<void>
  logout: (notice?: string) => void
  /** Call with any API error: signs out on 401 and reports whether it did. */
  handleAuthError: (err: unknown) => boolean
}

const AuthContext = createContext<AuthState | null>(null)

/**
 * The access token lives in memory only (never localStorage), as decided in ADR-0005.
 * Reloading the page therefore signs the user out. This is a deliberate MVP trade-off.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const expiryTimer = useRef<number | undefined>(undefined)

  const logout = useCallback((message?: string) => {
    window.clearTimeout(expiryTimer.current)
    setSession(null)
    setNotice(message ?? null)
    window.location.hash = ''
  }, [])

  const login = useCallback(
    async (email: string, password: string) => {
      const tok = await api.login(email, password)
      const me = await api.me(tok.access_token)
      setNotice(null)
      setSession({ token: tok.access_token, me })
      window.clearTimeout(expiryTimer.current)
      expiryTimer.current = window.setTimeout(
        () => logout('Your session has expired. Please sign in again.'),
        tok.expires_in * 1000,
      )
    },
    [logout],
  )

  const handleAuthError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        logout('Your session is no longer valid. Please sign in again.')
        return true
      }
      return false
    },
    [logout],
  )

  useEffect(() => () => window.clearTimeout(expiryTimer.current), [])

  const value = useMemo(
    () => ({ session, notice, login, logout, handleAuthError }),
    [session, notice, login, logout, handleAuthError],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react/only-export-components
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}
