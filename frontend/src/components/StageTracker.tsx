import type { Job, ProcessingStatus } from '../api/types'
import { STATUS_LABELS, formatDateTime, formatDuration } from '../lib/format'

type StageState = 'done' | 'current' | 'failed' | 'pending'

/**
 * Shows the pipeline as named stages. No percentage is shown: the backend reports which
 * stage a job is in, not how far through it is.
 */
export function StageTracker({ stages, job }: { stages: ProcessingStatus[]; job: Job | null }) {
  // Earlier attempts are history: only the current one tells what is done.
  const reached = new Map(
    job?.stages
      .filter((e) => e.attempt === job.attempt || e.status === 'uploaded')
      .map((e) => [e.status, e]) ?? [],
  )
  const failed = job?.status === 'failed'
  const current = job?.status

  const stateOf = (stage: ProcessingStatus): StageState => {
    if (failed && job?.current_stage === stage) return 'failed'
    if (stage === current && stage !== 'completed') return 'current'
    if (reached.has(stage)) return 'done'
    return 'pending'
  }

  return (
    <ol className="stages" aria-label="Processing stages">
      {stages.map((stage) => {
        const state = stateOf(stage)
        const event = reached.get(stage)
        return (
          <li key={stage} className={`stage stage-${state}`}>
            <span className="stage-marker" aria-hidden="true" />
            <span className="stage-name">{STATUS_LABELS[stage]}</span>
            <span className="visually-hidden">
              {state === 'done' ? 'done' : state === 'current' ? 'in progress' : state === 'failed' ? 'failed' : 'not started'}
            </span>
            {event && (
              <span className="stage-meta muted small">
                {formatDateTime(event.occurred_at)} {formatDuration(event.duration_ms)}
              </span>
            )}
          </li>
        )
      })}
    </ol>
  )
}
