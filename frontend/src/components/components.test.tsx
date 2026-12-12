import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Job, UploadPolicy } from '../api/types'
import { AuthProvider } from '../auth/AuthContext'
import { LoginPage } from '../pages/LoginPage'
import { StageTracker } from './StageTracker'
import { UploadPanel } from './UploadPanel'

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => vi.unstubAllGlobals())

describe('LoginPage', () => {
  it('shows the server error message on failed sign-in', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(401, { error: { code: 'INVALID_CREDENTIALS', message: 'Invalid email or password.', request_id: 'abc12345' } }),
      ),
    )
    render(
      <AuthProvider>
        <LoginPage />
      </AuthProvider>,
    )
    await userEvent.type(screen.getByLabelText('Email'), 'a@b.example')
    await userEvent.type(screen.getByLabelText('Password'), 'wrong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid email or password.')
    expect(screen.getByRole('alert')).toHaveTextContent('abc12345')
  })
})

describe('UploadPanel', () => {
  const policy: UploadPolicy = {
    max_file_bytes: 100,
    max_files_per_upload: 2,
    allowed_extensions: ['.pdf', '.txt'],
    formats: ['pdf', 'txt'],
  }

  it('lists selected files and flags problems before upload', async () => {
    render(
      <AuthProvider>
        <UploadPanel policy={policy} onUploaded={() => {}} />
      </AuthProvider>,
    )
    const input = screen.getByTestId('file-input')
    await userEvent.upload(input, [new File(['hello'], 'ok.txt'), new File(['x'.repeat(200)], 'big.pdf')], {
      applyAccept: false,
    })
    const list = screen.getByRole('list', { name: 'Selected files' })
    expect(list).toHaveTextContent('ok.txt')
    expect(list).toHaveTextContent('Larger than the 100 B limit.')
    expect(screen.getByRole('button', { name: 'Upload 1 file' })).toBeEnabled()

    await userEvent.click(screen.getByRole('button', { name: 'Remove big.pdf' }))
    await waitFor(() => expect(list).not.toHaveTextContent('big.pdf'))
  })

  it('blocks unsupported types', async () => {
    render(
      <AuthProvider>
        <UploadPanel policy={policy} onUploaded={() => {}} />
      </AuthProvider>,
    )
    await userEvent.upload(screen.getByTestId('file-input'), new File(['MZ'], 'tool.exe'), { applyAccept: false })
    expect(screen.getByText(/Unsupported file type \.exe/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload 0 files' })).toBeDisabled()
  })
})

describe('StageTracker', () => {
  const job = (status: Job['status'], current: string, reached: Job['status'][]): Job => ({
    id: 'j', document_id: 'd', status, current_stage: current, attempt: 1, retry_count: 0, retryable: false,
    manual_retry_count: 0, can_retry: false, can_cancel: false, error: null,
    created_at: '2026-01-01T00:00:00Z', started_at: null, completed_at: null,
    stages: reached.map((s) => ({ status: s, occurred_at: '2026-01-01T00:00:00Z', duration_ms: 5, attempt: 1 })),
  })

  it('marks the failed stage and shows no percentages', () => {
    render(
      <StageTracker
        stages={['uploaded', 'queued', 'extracting', 'completed']}
        job={job('failed', 'extracting', ['uploaded', 'queued', 'extracting'])}
      />,
    )
    const items = screen.getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('done')
    expect(items[2]).toHaveTextContent('failed')
    expect(items[3]).toHaveTextContent('not started')
    expect(document.body.textContent).not.toMatch(/%/)
  })

  it('ignores stages of earlier attempts after a retry', () => {
    const retried = job('queued', 'queued', ['uploaded', 'queued', 'extracting'])
    retried.attempt = 2
    retried.stages.push({ status: 'queued', occurred_at: '2026-01-01T00:01:00Z', duration_ms: null, attempt: 2 })
    render(<StageTracker stages={['uploaded', 'queued', 'extracting', 'completed']} job={retried} />)
    const items = screen.getAllByRole('listitem')
    expect(items[1]).toHaveTextContent('in progress')
    expect(items[2]).toHaveTextContent('not started')
  })
})
