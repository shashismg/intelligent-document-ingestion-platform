import { useState } from 'react'
import { api } from '../api/client'
import type { DocumentDetail } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { links } from '../lib/router'
import { ErrorMessage } from './ErrorMessage'

interface Props {
  doc: DocumentDetail
  onChanged: () => Promise<void>
}

/** Retry and cancel are offered only when the server says they are possible. */
export function DocumentActions({ doc, onChanged }: Props) {
  const { session, handleAuthError } = useAuth()
  const token = session?.token ?? ''
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<unknown>(null)

  const run = async (action: () => Promise<unknown>, after: () => Promise<void> | void) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      await after()
    } catch (err) {
      if (!handleAuthError(err)) setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="row">
        {doc.job?.can_retry && (
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void run(() => api.retryDocument(token, doc.id), onChanged)}
          >
            Retry
          </button>
        )}
        {doc.job?.can_cancel && (
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => void run(() => api.cancelDocument(token, doc.id), onChanged)}
          >
            Cancel processing
          </button>
        )}
        {confirming ? (
          <span className="row" role="group" aria-label="Confirm deletion">
            <span>Delete the file and everything indexed from it? This cannot be undone.</span>
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={() =>
                void run(
                  () => api.deleteDocument(token, doc.id),
                  () => {
                    window.location.hash = links.documents
                  },
                )
              }
            >
              Delete permanently
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setConfirming(false)}>
              Keep
            </button>
          </span>
        ) : (
          <button type="button" className="btn" disabled={busy} onClick={() => setConfirming(true)}>
            Delete
          </button>
        )}
      </div>
      <ErrorMessage error={error} />
    </>
  )
}
