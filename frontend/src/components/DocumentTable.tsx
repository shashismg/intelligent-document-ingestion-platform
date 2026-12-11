import type { DocumentSummary } from '../api/types'
import { formatBytes, formatDateTime } from '../lib/format'
import { links } from '../lib/router'
import { StatusBadge } from './StatusBadge'

export function DocumentTable({ documents }: { documents: DocumentSummary[] }) {
  if (documents.length === 0) {
    return <p className="muted">No documents yet. Upload one above.</p>
  }
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col">Type</th>
            <th scope="col">Size</th>
            <th scope="col">Uploaded</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {documents.map((d) => (
            <tr key={d.id}>
              <td>
                <a href={links.document(d.id)}>{d.filename}</a>
                {d.error && <div className="file-problem small">{d.error.message}</div>}
              </td>
              <td>{d.detected_format?.toUpperCase() ?? '—'}</td>
              <td>{formatBytes(d.size_bytes)}</td>
              <td>{formatDateTime(d.created_at)}</td>
              <td>
                <StatusBadge status={d.status} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
