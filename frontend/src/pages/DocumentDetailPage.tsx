import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { DocumentDetail } from '../api/types'
import { TERMINAL_STATUSES } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { ChunkList } from '../components/ChunkList'
import { DocumentActions } from '../components/DocumentActions'
import { ErrorMessage } from '../components/ErrorMessage'
import { Field } from '../components/Field'
import { ProcessingSummary } from '../components/ProcessingSummary'
import { StageTracker } from '../components/StageTracker'
import { StatusBadge } from '../components/StatusBadge'
import { formatBytes, formatDateTime } from '../lib/format'
import { links } from '../lib/router'

const POLL_MS = 3000

export function DocumentDetailPage({ id }: { id: string }) {
  const { session, handleAuthError } = useAuth()
  const token = session?.token ?? ''
  const [doc, setDoc] = useState<DocumentDetail | null>(null)
  const [error, setError] = useState<unknown>(null)

  const load = useCallback(async () => {
    try {
      setDoc(await api.getDocument(token, id))
      setError(null)
    } catch (err) {
      if (!handleAuthError(err)) setError(err)
    }
  }, [token, id, handleAuthError])

  useEffect(() => {
    // Data fetch: state is set after the request resolves, not synchronously.
    // oxlint-disable-next-line react/set-state-in-effect
    void load()
  }, [load])

  const active = doc ? !TERMINAL_STATUSES.has(doc.status) : false
  useEffect(() => {
    if (!active) return
    const t = window.setInterval(() => void load(), POLL_MS)
    return () => window.clearInterval(t)
  }, [active, load])

  return (
    <>
      <p>
        <a href={links.documents}>← All documents</a>
      </p>
      <ErrorMessage error={error} />
      {doc && (
        <>
          <section className="card" aria-labelledby="doc-heading">
            <div className="row spread">
              <h2 id="doc-heading" className="break">{doc.filename}</h2>
              <StatusBadge status={doc.status} />
            </div>
            <DocumentActions doc={doc} onChanged={load} />
            {doc.error && (
              <div className="alert alert-error" role="alert">
                <strong>{doc.error.stage ? `Failed during ${doc.error.stage}: ` : 'Failed: '}</strong>
                {doc.error.message}
              </div>
            )}
            <dl className="fields">
              <Field label="Detected type">
                {doc.detected_format?.toUpperCase()} <span className="muted small">{doc.detected_mime_type}</span>
              </Field>
              <Field label="Size">{formatBytes(doc.size_bytes)}</Field>
              <Field label="Uploaded">{formatDateTime(doc.created_at)}</Field>
              <Field label="Last update">{formatDateTime(doc.updated_at)}</Field>
              <Field label="SHA-256">
                <code className="break small">{doc.checksum_sha256}</code>
              </Field>
              <Field label="Document ID">
                <code className="small">{doc.id}</code>
              </Field>
            </dl>
          </section>

          <section className="card" aria-labelledby="stages-heading">
            <h3 id="stages-heading">Processing</h3>
            <StageTracker stages={doc.pipeline_stages} job={doc.job} />
            {doc.job && (
              <p className="muted small">
                Job <code>{doc.job.id}</code> · attempt {doc.job.attempt}
                {doc.job.retry_count > 0 && ` · ${doc.job.retry_count} automatic retries`}
              </p>
            )}
          </section>

          <ProcessingSummary doc={doc} />
          {doc.status === 'completed' && session?.me.role !== 'platform_admin' && (
            <ChunkList documentId={doc.id} format={doc.detected_format} />
          )}
        </>
      )}
    </>
  )
}
