import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { api } from '../api/client'
import type { DocumentDetail } from '../api/types'
import { TERMINAL_STATUSES } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { ErrorMessage } from '../components/ErrorMessage'
import { StageTracker } from '../components/StageTracker'
import { StatusBadge } from '../components/StatusBadge'
import { formatBytes, formatDateTime } from '../lib/format'
import { links } from '../lib/router'

const POLL_MS = 3000

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children ?? '—'}</dd>
    </>
  )
}

const notYet = <span className="muted">Not available yet</span>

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
            {doc.status === 'uploaded' && (
              <p className="alert alert-info">
                Stored and waiting for processing. (The processing worker is added in a later
                milestone, so documents currently stay at this stage.)
              </p>
            )}
          </section>

          <section className="card" aria-labelledby="summary-heading">
            <h3 id="summary-heading">Processing summary</h3>
            <dl className="fields">
              <Field label="Extractor">
                {doc.extractor_name ? `${doc.extractor_name} ${doc.extractor_version ?? ''}` : notYet}
              </Field>
              <Field label="Chunking strategy">
                {doc.chunking_strategy
                  ? `${doc.chunking_strategy} (policy ${doc.chunking_policy_version ?? '?'})`
                  : notYet}
              </Field>
              <Field label="Chunks">{doc.chunk_count ?? notYet}</Field>
              <Field label="Embedding model">
                {doc.embedding_model ? `${doc.embedding_provider} / ${doc.embedding_model}` : notYet}
              </Field>
            </dl>
          </section>
        </>
      )}
    </>
  )
}
