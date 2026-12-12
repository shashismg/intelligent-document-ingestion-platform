import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { DocumentList, UploadPolicy } from '../api/types'
import { TERMINAL_STATUSES } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { DocumentTable } from '../components/DocumentTable'
import { ErrorMessage } from '../components/ErrorMessage'
import { Pager } from '../components/Pager'
import { UploadPanel } from '../components/UploadPanel'

const POLL_MS = 4000
const PAGE_SIZE = 25

export function DocumentsPage() {
  const { session, handleAuthError } = useAuth()
  const token = session?.token ?? ''
  const [policy, setPolicy] = useState<UploadPolicy | null>(null)
  const [docs, setDocs] = useState<DocumentList | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [offset, setOffset] = useState(0)

  const load = useCallback(async () => {
    try {
      setDocs(await api.listDocuments(token, PAGE_SIZE, offset))
      setError(null)
    } catch (err) {
      if (!handleAuthError(err)) setError(err)
    }
  }, [token, offset, handleAuthError])

  useEffect(() => {
    api.uploadPolicy(token).then(setPolicy, (err: unknown) => {
      if (!handleAuthError(err)) setError(err)
    })
    // Data fetch: state is set after the request resolves, not synchronously.
    // oxlint-disable-next-line react/set-state-in-effect
    void load()
  }, [token, load, handleAuthError])

  // Poll only while something is still processing.
  const active = docs?.items.some((d) => !TERMINAL_STATUSES.has(d.status)) ?? false
  useEffect(() => {
    if (!active) return
    const id = window.setInterval(() => void load(), POLL_MS)
    return () => window.clearInterval(id)
  }, [active, load])

  return (
    <>
      {policy && <UploadPanel policy={policy} onUploaded={() => void load()} />}
      <section className="card" aria-labelledby="docs-heading">
        <div className="row spread">
          <h2 id="docs-heading">Documents {docs && <span className="muted">({docs.total})</span>}</h2>
          <button type="button" className="btn" onClick={() => void load()}>
            Refresh
          </button>
        </div>
        <ErrorMessage error={error} />
        {docs ? <DocumentTable documents={docs.items} /> : !error && <p className="muted">Loading…</p>}
        {docs && <Pager total={docs.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />}
        {active && <p className="muted small">Status updates automatically while documents are processing.</p>}
      </section>
    </>
  )
}
