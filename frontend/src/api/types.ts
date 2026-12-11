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
}

export interface Job {
  id: string
  status: ProcessingStatus
  current_stage: string | null
  attempt: number
  retry_count: number
  retryable: boolean
  created_at: string
  started_at: string | null
  completed_at: string | null
  stages: StageEvent[]
}

export interface DocumentDetail extends DocumentSummary {
  detected_mime_type: string | null
  declared_content_type: string | null
  checksum_sha256: string
  extractor_name: string | null
  extractor_version: string | null
  chunking_strategy: string | null
  chunking_policy_version: string | null
  chunking_decision: Record<string, unknown> | null
  embedding_provider: string | null
  embedding_model: string | null
  extraction_summary: Record<string, unknown> | null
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
