import type { ProcessingStatus } from '../api/types'

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`
}

export function formatDateTime(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString()
}

export function formatDuration(ms: number | null): string {
  if (ms === null) return ''
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`
}

export const STATUS_LABELS: Record<ProcessingStatus, string> = {
  uploaded: 'Uploaded',
  queued: 'Queued',
  validating: 'Validating',
  extracting: 'Extracting',
  analyzing: 'Analyzing',
  chunking: 'Chunking',
  embedding: 'Embedding',
  indexing: 'Indexing',
  completed: 'Indexed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}
