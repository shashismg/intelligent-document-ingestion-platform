import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { ChunkList as Page } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { formatSource } from '../lib/format'
import { ErrorMessage } from './ErrorMessage'
import { Pager } from './Pager'

const PAGE_SIZE = 10

/** The indexed chunks. Text is rendered as plain text, never as HTML. */
export function ChunkList({ documentId, format }: { documentId: string; format: string | null }) {
  const { session, handleAuthError } = useAuth()
  const token = session?.token ?? ''
  const [page, setPage] = useState<Page | null>(null)
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    let stale = false
    api.listChunks(token, documentId, PAGE_SIZE, offset).then(
      (p) => {
        if (stale) return
        setPage(p)
        setError(null)
      },
      (err: unknown) => {
        if (!stale && !handleAuthError(err)) setError(err)
      },
    )
    return () => {
      stale = true
    }
  }, [token, documentId, offset, handleAuthError])

  return (
    <section className="card" aria-labelledby="chunks-heading">
      <h3 id="chunks-heading">Indexed chunks {page && <span className="muted">({page.total})</span>}</h3>
      <ErrorMessage error={error} />
      {page && (
        <>
          <ol className="chunks" aria-label="Indexed chunks">
            {page.items.map((c) => (
              <li key={c.id} className="chunk">
                <div className="muted small">
                  {[
                    `#${c.index + 1}`,
                    formatSource(c.source, format),
                    c.source.heading_path?.join(' > '),
                    `${c.token_count} tokens`,
                    c.source.ocr && 'recognised text',
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </div>
                <pre className="chunk-text">{c.text}</pre>
              </li>
            ))}
          </ol>
          <Pager total={page.total} limit={PAGE_SIZE} offset={offset} onChange={setOffset} />
        </>
      )}
    </section>
  )
}
