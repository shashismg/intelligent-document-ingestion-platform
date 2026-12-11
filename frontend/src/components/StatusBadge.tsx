import type { ProcessingStatus } from '../api/types'
import { TERMINAL_STATUSES } from '../api/types'
import { STATUS_LABELS } from '../lib/format'

export function StatusBadge({ status }: { status: ProcessingStatus }) {
  const tone =
    status === 'completed' ? 'ok' : status === 'failed' ? 'bad' : status === 'cancelled' ? 'neutral' : 'busy'
  return (
    <span className={`badge badge-${tone}`}>
      {!TERMINAL_STATUSES.has(status) && <span className="dot" aria-hidden="true" />}
      {STATUS_LABELS[status]}
    </span>
  )
}
