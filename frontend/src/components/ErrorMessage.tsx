import { ApiError } from '../api/client'

export function ErrorMessage({ error }: { error: unknown }) {
  if (!error) return null
  const message = error instanceof Error ? error.message : String(error)
  const requestId = error instanceof ApiError ? error.requestId : null
  return (
    <div className="alert alert-error" role="alert">
      <span>{message}</span>
      {requestId && <span className="muted small"> Reference: {requestId}</span>}
    </div>
  )
}
