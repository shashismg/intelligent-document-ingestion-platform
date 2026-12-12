import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { Metrics, ProcessingStatus } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { ErrorMessage } from '../components/ErrorMessage'
import { Field } from '../components/Field'
import { STATUS_LABELS, formatDateTime, formatDuration } from '../lib/format'

const WINDOWS = [1, 7, 30, 90]

const stageLabel = (stage: string | null) =>
  stage ? (STATUS_LABELS[stage as ProcessingStatus] ?? stage) : '—'

export function OverviewPage() {
  const { session, handleAuthError } = useAuth()
  const token = session?.token ?? ''
  const [days, setDays] = useState(7)
  const [data, setData] = useState<Metrics | null>(null)
  const [error, setError] = useState<unknown>(null)

  const load = useCallback(async () => {
    try {
      setData(await api.metrics(token, days))
      setError(null)
    } catch (err) {
      if (!handleAuthError(err)) setError(err)
    }
  }, [token, days, handleAuthError])

  useEffect(() => {
    // Data fetch: state is set after the request resolves, not synchronously.
    // oxlint-disable-next-line react/set-state-in-effect
    void load()
  }, [load])

  const platform = data?.platform
  return (
    <>
      <section className="card" aria-labelledby="overview-heading">
        <div className="row spread">
          <h2 id="overview-heading">
            {data?.scope === 'platform' ? 'Ingestion across all tenants' : 'Ingestion overview'}
          </h2>
          <div className="row">
            <label htmlFor="window" className="inline">
              Uploaded in the last
            </label>
            <select id="window" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {WINDOWS.map((d) => (
                <option key={d} value={d}>
                  {d === 1 ? '24 hours' : `${d} days`}
                </option>
              ))}
            </select>
            <button type="button" className="btn" onClick={() => void load()}>
              Refresh
            </button>
          </div>
        </div>
        <ErrorMessage error={error} />
        {data && (
          <dl className="fields">
            {platform && (
              <>
                <Field label="Workers online">{platform.workers_online ?? 'Unknown: queue not reachable'}</Field>
                <Field label="Waiting in the queue">{platform.queue_depth ?? 'Unknown'}</Field>
              </>
            )}
            <Field label="Documents">{data.documents}</Field>
            <Field label="By status">
              {Object.entries(data.by_status)
                .map(([s, n]) => `${n} ${STATUS_LABELS[s as ProcessingStatus].toLowerCase()}`)
                .join(', ') || '—'}
            </Field>
            <Field label="Indexed in the last hour">{data.completed_last_hour}</Field>
            <Field label="Failure rate">
              {data.failure_rate === null ? '—' : `${(data.failure_rate * 100).toFixed(1)}%`}
            </Field>
            <Field label="Retries">
              {data.automatic_retries} automatic, {data.manual_retries} manual
            </Field>
            <Field label="Documents with extraction notes">{data.documents_with_warnings}</Field>
            <Field label="Chunks">
              {data.chunks_total.toLocaleString()}
              {data.avg_chunks_per_document !== null && ` (${data.avg_chunks_per_document} per document)`}
            </Field>
          </dl>
        )}
      </section>

      {data && data.stage_latency.length > 0 && (
        <section className="card" aria-labelledby="latency-heading">
          <h3 id="latency-heading">Time per stage</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Stage</th>
                  <th scope="col">Type</th>
                  <th scope="col" className="num">Runs</th>
                  <th scope="col" className="num">Average</th>
                  <th scope="col" className="num">Median</th>
                  <th scope="col" className="num">95th percentile</th>
                </tr>
              </thead>
              <tbody>
                {data.stage_latency.map((x) => (
                  <tr key={`${x.stage}-${x.format}`}>
                    <td>{stageLabel(x.stage)}</td>
                    <td>{x.format.toUpperCase()}</td>
                    <td className="num">{x.runs}</td>
                    <td className="num">{formatDuration(x.avg_ms)}</td>
                    <td className="num">{formatDuration(x.p50_ms)}</td>
                    <td className="num">{formatDuration(x.p95_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {data && data.recent_failures.length > 0 && (
        <section className="card" aria-labelledby="failures-heading">
          <h3 id="failures-heading">Recent failures</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Document</th>
                  <th scope="col">Type</th>
                  <th scope="col">Stage</th>
                  <th scope="col">Reason</th>
                  <th scope="col" className="num">Attempts</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_failures.map((f) => (
                  <tr key={f.job_id}>
                    <td>{formatDateTime(f.occurred_at)}</td>
                    <td>
                      {data.scope === 'tenant' ? (
                        <a href={`#/documents/${f.document_id}`}>{f.document_id.slice(0, 8)}</a>
                      ) : (
                        <code className="small">{f.document_id}</code>
                      )}
                    </td>
                    <td>{f.format?.toUpperCase() ?? '—'}</td>
                    <td>{stageLabel(f.stage)}</td>
                    <td>
                      <code className="small">{f.error_code}</code>
                    </td>
                    <td className="num">{f.attempts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  )
}
