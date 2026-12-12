import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type { Chunk, DocumentDetail, Job, Metrics } from '../api/types'
import { AuthProvider } from '../auth/AuthContext'
import { formatSource } from '../lib/format'

const ID = '11111111-2222-3333-4444-555555555555'

function makeJob(fields: Partial<Job> = {}): Job {
  return {
    id: 'job', document_id: ID, status: 'completed', current_stage: 'completed', attempt: 1, retry_count: 0,
    manual_retry_count: 0, retryable: false, can_retry: false, can_cancel: false, error: null,
    created_at: '2026-01-01T00:00:00Z', started_at: null, completed_at: null, stages: [], ...fields,
  }
}

function makeDoc(fields: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    id: ID, filename: 'report.pdf', size_bytes: 2048, detected_format: 'pdf', status: 'completed',
    uploaded_by: 'u', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', error: null,
    detected_mime_type: 'application/pdf', declared_content_type: null, checksum_sha256: 'abc',
    extractor_name: 'docling', extractor_version: '2', extractor_reason: 'Every page has usable text.', chunking_strategy: 'section', chunking_policy_version: '1',
    chunking_decision: { policy: 'section', decided_by: 'rule', rule: 'clear_headings', reason: '4 headings cover 100% of the text.' },
    embedding_provider: 'fastembed', embedding_model: 'bge', embedding_reason: null, chunk_count: 12,
    extraction_summary: {
      page_count: 3, ocr_pages: [2], ocr_confidence: 0.91, element_count: 5, elements_by_type: { heading: 4, table: 1 },
      char_count: 1234, warning_count: 1, warnings: [{ code: 'IMAGES_SKIPPED', message: '1 images were not indexed.', page: 2 }],
    },
    job: makeJob(), pipeline_stages: ['uploaded', 'queued', 'completed'], ...fields,
  }
}

const chunk = (index: number, text: string): Chunk => ({
  id: `c${index}`, index, text, token_count: 7, strategy: 'section', policy_version: '1',
  source: { page_start: 1, page_end: 2, heading_path: ['Report', 'Results'] },
})

const metrics: Metrics = {
  scope: 'platform', window_days: 7, documents: 3, by_status: { completed: 2, failed: 1 }, completed_last_hour: 2,
  failure_rate: 0.3333, automatic_retries: 1, manual_retries: 0, documents_with_warnings: 1, chunks_total: 40,
  avg_chunks_per_document: 20, failures_by_code: { CORRUPT_FILE: 1 },
  stage_latency: [{ stage: 'extracting', format: 'pdf', runs: 2, avg_ms: 1500, p50_ms: 1400, p95_ms: 1600 }],
  recent_failures: [{
    tenant_id: 't', document_id: ID, job_id: 'j', format: 'pdf', stage: 'extracting', error_code: 'CORRUPT_FILE',
    attempts: 1, occurred_at: '2026-01-01T00:00:00Z',
  }],
  platform: { queue_depth: 4, workers_online: 1 },
}

/** A tiny fake server: routes by method and path, and records the calls. */
function serve(role: string, routes: Record<string, () => [number, unknown]>) {
  const calls: string[] = []
  const all: Record<string, () => [number, unknown]> = {
    'POST /auth/login': () => [200, { access_token: 't', token_type: 'bearer', expires_in: 600 }],
    'GET /auth/me': () => [200, { user_id: 'u', email: 'a@b.example', role, tenant_id: 't', tenant_name: 'acme' }],
    'GET /upload-policy': () => [200, { max_file_bytes: 1, max_files_per_upload: 1, allowed_extensions: ['.pdf'], formats: [] }],
    'GET /documents': () => [200, { items: [], total: 0, limit: 25, offset: 0 }],
    ...routes,
  }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.replace('/api/v1', '')
    calls.push(`${init?.method ?? 'GET'} ${path}`)
    const route = all[`${init?.method ?? 'GET'} ${path.split('?')[0]}`]
    const [status, body] = route ? route() : [404, { error: { code: 'NOT_FOUND', message: 'Not found.' } }]
    return new Response(status === 204 ? null : JSON.stringify(body), { status })
  }))
  return calls
}

async function open(hash: string) {
  render(<AuthProvider><App /></AuthProvider>)
  await userEvent.type(screen.getByLabelText('Email'), 'a@b.example')
  await userEvent.type(screen.getByLabelText('Password'), 'a-long-password')
  window.location.hash = hash
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.location.hash = ''
})

describe('document page', () => {
  it('explains the processing and shows chunks as plain text', async () => {
    const calls = serve('tenant_user', {
      [`GET /documents/${ID}`]: () => [200, makeDoc()],
      [`GET /documents/${ID}/chunks`]: () => [200, {
        items: [chunk(0, '<img src=x onerror="alert(1)"> first')], total: 12, limit: 10, offset: 0,
      }],
    })
    await open(`#/documents/${ID}`)
    expect(await screen.findByText('4 headings cover 100% of the text.')).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /^Extractor docling/ })).toHaveTextContent('Every page has usable text.')
    expect(screen.getByRole('row', { name: /^Embedding model bge/ })).toHaveTextContent('Not recorded.')
    expect(screen.getByText('4 headings, 1 tables')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Extraction notes' })).toHaveTextContent('1 images were not indexed. (page 2)')
    expect(await screen.findByText(/first/)).toHaveTextContent('<img src=x')
    expect(document.querySelector('img')).toBeNull()
    expect(screen.getByText(/Pages 1–2 · Report > Results · 7 tokens/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(calls).toContain(`GET /documents/${ID}/chunks?limit=10&offset=10`))
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })

  it('retries an eligible failure', async () => {
    let status: 'failed' | 'queued' = 'failed'
    serve('tenant_user', {
      [`GET /documents/${ID}`]: () => [200, makeDoc({
        status, error: status === 'failed' ? { code: 'X', message: 'The search index is temporarily unavailable.', stage: 'indexing' } : null,
        job: makeJob({ status, can_retry: status === 'failed', can_cancel: status === 'queued' }),
      })],
      [`POST /documents/${ID}/retry`]: () => {
        status = 'queued'
        return [202, makeJob({ status })]
      },
    })
    await open(`#/documents/${ID}`)
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed during indexing: The search index is temporarily')
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('button', { name: 'Cancel processing' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('deletes only after confirmation, and reports a failure', async () => {
    let works = false
    const calls = serve('tenant_user', {
      [`GET /documents/${ID}`]: () => [200, makeDoc({ status: 'failed', job: makeJob({ status: 'failed' }) })],
      [`DELETE /documents/${ID}`]: () => works ? [204, null] : [503, { error: { code: 'DELETE_INCOMPLETE', message: 'Try again in a moment.' } }],
    })
    const deletes = () => calls.filter((c) => c.startsWith('DELETE')).length
    await open(`#/documents/${ID}`)
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
    expect(deletes()).toBe(0)

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete permanently' }))
    expect(await screen.findByText('Try again in a moment.')).toBeInTheDocument()
    works = true
    await userEvent.click(screen.getByRole('button', { name: 'Delete permanently' }))
    expect(await screen.findByText('No documents yet. Upload one above.')).toBeInTheDocument()
  })
})

describe('overview page', () => {
  it('shows platform health without links into tenants', async () => {
    serve('platform_admin', { 'GET /metrics': () => [200, metrics] })
    await open('#/overview')
    expect(await screen.findByText('Ingestion across all tenants')).toBeInTheDocument()
    expect(screen.getByText('33.3%')).toBeInTheDocument()
    expect(screen.getByText('1.6 s')).toBeInTheDocument()
    const failures = screen.getByRole('region', { name: 'Recent failures' })
    expect(failures).toHaveTextContent('CORRUPT_FILE')
    expect(within(failures).queryByRole('link')).toBeNull()
  })

  it('is not offered to regular users', async () => {
    const calls = serve('tenant_user', {})
    await open('#/overview')
    expect(await screen.findByText('No documents yet. Upload one above.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Overview' })).toBeNull()
    expect(calls.some((c) => c.includes('/metrics'))).toBe(false)
  })
})

describe('formatSource', () => {
  it('names the place in terms of the format', () => {
    expect(formatSource({ sheet: 'Costs', row_start: 2, row_end: 9 }, 'xlsx')).toBe('Sheet Costs, rows 2–9')
    expect(formatSource({ row_start: 3, row_end: 3 }, 'txt')).toBe('Line 3')
    expect(formatSource({ slide: 4 }, 'pptx')).toBe('Slide 4')
    expect(formatSource({}, 'docx')).toBe('')
  })
})
