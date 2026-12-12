// Mirrors backend/app/schemas. Keep in sync with the OpenAPI document (/api/v1/docs).

export type ProcessingStatus =
  | 'uploaded'
  | 'queued'
  | 'validating'
  | 'extracting'
  | 'analyzing'
  | 'chunking'
  | 'embedding'
  | 'indexing'
  | 'completed'
  | 'failed'
  | 'cancelled'

export const TERMINAL_STATUSES: ReadonlySet<ProcessingStatus> = new Set([
  'completed',
  'failed',
  'cancelled',
])

export interface TokenResponse {
  access_token: string
  token_type: 'bearer'
  expires_in: number
}

export interface Me {
  user_id: string
  email: string
  role: 'tenant_user' | 'tenant_admin' | 'platform_admin'
  tenant_id: string
  tenant_name: string
}

export interface ErrorInfo {
  code: string
  message: string
  stage?: string | null
}

export interface DocumentSummary {
  id: string
  filename: string
  size_bytes: number
  detected_format: string | null
  status: ProcessingStatus
  uploaded_by: string
  created_at: string
  updated_at: string
  error: ErrorInfo | null
}

export interface DocumentList {
  items: DocumentSummary[]
  total: number
  limit: number
  offset: number
}

export interface StageEvent {
  status: ProcessingStatus
  occurred_at: string
  duration_ms: number | null
  attempt: number
  details?: Record<string, unknown> | null
}

export interface Job {
  id: string
  document_id: string
  status: ProcessingStatus
  current_stage: string | null
  attempt: number
  retry_count: number
  manual_retry_count: number
  retryable: boolean
  can_retry: boolean
  can_cancel: boolean
  error: ErrorInfo | null
  created_at: string
  started_at: string | null
  completed_at: string | null
  stages: StageEvent[]
}

/** Where a chunk came from. Only the fields that apply to the format are present. */
export interface ChunkSource {
  page_start?: number
  page_end?: number
  slide?: number
  sheet?: string
  row_start?: number
  row_end?: number
  heading_path?: string[]
  ocr?: boolean
}

export interface Chunk {
  id: string
  index: number
  text: string
  token_count: number
  source: ChunkSource
  strategy: string
  policy_version: string
}

export interface ChunkList {
  items: Chunk[]
  total: number
  limit: number
  offset: number
}

export interface ExtractionWarning {
  code: string
  message: string
  page?: number
  slide?: number
  sheet?: string
}

export interface ExtractionSummary {
  page_count?: number
  slide_count?: number
  sheet_count?: number
  ocr_pages?: number[]
  ocr_confidence?: number
  element_count: number
  elements_by_type: Record<string, number>
  char_count: number
  warning_count: number
  warnings: ExtractionWarning[]
}

export interface ChunkingDecision {
  policy: string
  decided_by: 'override' | 'rule' | 'classifier'
  rule: string
  reason: string
}

export interface StageLatency {
  stage: string
  format: string
  runs: number
  avg_ms: number
  p50_ms: number
  p95_ms: number
}

export interface RecentFailure {
  tenant_id: string
  document_id: string
  job_id: string
  format: string | null
  stage: string | null
  error_code: string
  attempts: number
  occurred_at: string
}

export interface Metrics {
  scope: 'tenant' | 'platform'
  window_days: number
  documents: number
  by_status: Partial<Record<ProcessingStatus, number>>
  completed_last_hour: number
  failure_rate: number | null
  automatic_retries: number
  manual_retries: number
  documents_with_warnings: number
  chunks_total: number
  avg_chunks_per_document: number | null
  failures_by_code: Record<string, number>
  stage_latency: StageLatency[]
  recent_failures: RecentFailure[]
  platform: { queue_depth: number | null; workers_online: number | null } | null
}

export interface DocumentDetail extends DocumentSummary {
  detected_mime_type: string | null
  declared_content_type: string | null
  checksum_sha256: string
  extractor_name: string | null
  extractor_version: string | null
  extractor_reason: string | null
  chunking_strategy: string | null
  chunking_policy_version: string | null
  chunking_decision: ChunkingDecision | null
  embedding_provider: string | null
  embedding_model: string | null
  embedding_reason: string | null
  extraction_summary: ExtractionSummary | null
  chunk_count: number | null
  job: Job | null
  pipeline_stages: ProcessingStatus[]
}

export type UploadOutcome = 'accepted' | 'duplicate' | 'rejected' | 'failed'

export interface UploadItemResult {
  filename: string
  outcome: UploadOutcome
  document_id: string | null
  job_id: string | null
  status: ProcessingStatus | null
  error: ErrorInfo | null
}

export interface UploadResponse {
  results: UploadItemResult[]
}

export interface UploadPolicy {
  max_file_bytes: number
  max_files_per_upload: number
  allowed_extensions: string[]
  formats: string[]
}
