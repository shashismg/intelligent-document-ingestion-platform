import { useRef, useState } from 'react'
import type { DragEvent } from 'react'
import { uploadFiles } from '../api/client'
import type { UploadItemResult, UploadPolicy } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { formatBytes } from '../lib/format'
import { checkFiles } from '../lib/validation'
import type { FileCheck } from '../lib/validation'
import { links } from '../lib/router'
import { ErrorMessage } from './ErrorMessage'

const OUTCOME_TEXT: Record<UploadItemResult['outcome'], string> = {
  accepted: 'Accepted for processing',
  duplicate: 'Already uploaded. Showing the existing document',
  rejected: 'Rejected',
  failed: 'Failed. Try again later',
}

interface Props {
  policy: UploadPolicy
  onUploaded: () => void
}

export function UploadPanel({ policy, onUploaded }: Props) {
  const { session, handleAuthError } = useAuth()
  const inputRef = useRef<HTMLInputElement>(null)
  const [selected, setSelected] = useState<FileCheck[]>([])
  const [dragging, setDragging] = useState(false)
  const [progress, setProgress] = useState<{ loaded: number; total: number } | null>(null)
  const [results, setResults] = useState<UploadItemResult[] | null>(null)
  const [error, setError] = useState<unknown>(null)

  const uploading = progress !== null
  const valid = selected.filter((c) => c.problem === null)
  const tooMany = valid.length > policy.max_files_per_upload

  const addFiles = (list: FileList | null) => {
    if (!list || list.length === 0) return
    setResults(null)
    setError(null)
    setSelected((prev) => {
      const known = new Set(prev.map((c) => `${c.file.name}:${c.file.size}`))
      const fresh = Array.from(list).filter((f) => !known.has(`${f.name}:${f.size}`))
      return [...prev, ...checkFiles(fresh, policy)]
    })
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragging(false)
    if (!uploading) addFiles(e.dataTransfer.files)
  }

  const submit = async () => {
    if (!session || valid.length === 0 || tooMany) return
    setError(null)
    setProgress({ loaded: 0, total: 1 })
    try {
      const resp = await uploadFiles(session.token, valid.map((c) => c.file), setProgress)
      setResults(resp.results)
      setSelected([])
      onUploaded()
    } catch (err) {
      if (!handleAuthError(err)) setError(err)
    } finally {
      setProgress(null)
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  const percent = progress ? Math.round((progress.loaded / progress.total) * 100) : 0

  return (
    <section className="card" aria-labelledby="upload-heading">
      <h2 id="upload-heading">Upload documents</h2>
      <div
        className={`dropzone${dragging ? ' dropzone-active' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <p>Drag and drop files here, or</p>
        <button
          type="button"
          className="btn"
          onClick={() => inputRef.current?.click()}
          disabled={uploading}
        >
          Choose files
        </button>
        <input
          ref={inputRef}
          type="file"
          multiple
          hidden
          accept={policy.allowed_extensions.join(',')}
          onChange={(e) => addFiles(e.target.files)}
          data-testid="file-input"
        />
        <p className="muted small">
          {policy.allowed_extensions.join(' ')} · up to {formatBytes(policy.max_file_bytes)} each ·{' '}
          {policy.max_files_per_upload} files per upload
        </p>
      </div>

      {selected.length > 0 && (
        <ul className="file-list" aria-label="Selected files">
          {selected.map((c) => (
            <li key={`${c.file.name}:${c.file.size}`} className={c.problem ? 'file-bad' : ''}>
              <span className="file-name">{c.file.name}</span>
              <span className="muted small">{formatBytes(c.file.size)}</span>
              {c.problem && <span className="file-problem">{c.problem}</span>}
              <button
                type="button"
                className="btn-link"
                aria-label={`Remove ${c.file.name}`}
                disabled={uploading}
                onClick={() => setSelected((prev) => prev.filter((x) => x !== c))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      {tooMany && (
        <p className="alert alert-error" role="alert">
          Select at most {policy.max_files_per_upload} files per upload.
        </p>
      )}

      {selected.length > 0 && (
        <div className="row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={submit}
            disabled={uploading || valid.length === 0 || tooMany}
          >
            {uploading ? 'Uploading…' : `Upload ${valid.length} file${valid.length === 1 ? '' : 's'}`}
          </button>
          {selected.length > valid.length && (
            <span className="muted small">Files with problems will be skipped.</span>
          )}
        </div>
      )}

      {uploading && (
        <div className="progress" aria-live="polite">
          <progress max={100} value={percent} aria-label="Upload progress" />
          <span className="small">
            {formatBytes(progress.loaded)} of {formatBytes(progress.total)} sent ({percent}%)
          </span>
        </div>
      )}

      <ErrorMessage error={error} />

      {results && (
        <ul className="results" aria-live="polite" aria-label="Upload results">
          {results.map((r, i) => (
            <li key={`${r.filename}-${i}`} className={`result result-${r.outcome}`}>
              <span className="file-name">{r.filename}</span>
              <span>{OUTCOME_TEXT[r.outcome]}</span>
              {r.error && <span className="file-problem">{r.error.message}</span>}
              {r.document_id && (
                <a href={links.document(r.document_id)} className="small">
                  View
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
