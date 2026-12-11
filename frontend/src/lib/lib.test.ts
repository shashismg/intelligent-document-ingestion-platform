import { describe, expect, it } from 'vitest'
import { toApiError } from '../api/client'
import type { UploadPolicy } from '../api/types'
import { formatBytes, formatDuration } from './format'
import { parseHash } from './router'
import { checkFiles, extensionOf } from './validation'

const policy: UploadPolicy = {
  max_file_bytes: 1000,
  max_files_per_upload: 2,
  allowed_extensions: ['.pdf', '.txt'],
  formats: ['pdf', 'txt'],
}

const file = (name: string, size: number) => new File(['x'.repeat(size)], name)

describe('checkFiles', () => {
  it('accepts allowed files', () => {
    expect(checkFiles([file('a.PDF', 10)], policy)[0]?.problem).toBeNull()
  })
  it('flags unsupported extension, empty and oversized files', () => {
    const [ext, empty, big] = checkFiles([file('a.exe', 5), file('b.txt', 0), file('c.txt', 1001)], policy)
    expect(ext?.problem).toMatch(/Unsupported file type \.exe/)
    expect(empty?.problem).toMatch(/empty/)
    expect(big?.problem).toMatch(/Larger than/)
  })
  it('extracts extensions', () => {
    expect(extensionOf('report.final.PDF')).toBe('.pdf')
    expect(extensionOf('noext')).toBe('')
    expect(extensionOf('.hidden')).toBe('')
  })
})

describe('format', () => {
  it('formats bytes', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1536)).toBe('1.5 KB')
    expect(formatBytes(50 * 1024 * 1024)).toBe('50 MB')
  })
  it('formats durations', () => {
    expect(formatDuration(null)).toBe('')
    expect(formatDuration(250)).toBe('250 ms')
    expect(formatDuration(2500)).toBe('2.5 s')
  })
})

describe('toApiError', () => {
  it('uses the server envelope', () => {
    const err = toApiError(401, { error: { code: 'INVALID_CREDENTIALS', message: 'Nope', request_id: 'r1' } }, null)
    expect(err).toMatchObject({ status: 401, code: 'INVALID_CREDENTIALS', message: 'Nope', requestId: 'r1' })
  })
  it('falls back for network errors and non-JSON bodies', () => {
    expect(toApiError(0, null, null).code).toBe('NETWORK_ERROR')
    const err = toApiError(502, '<html>', 'hdr-id')
    expect(err.message).toBe('Request failed (HTTP 502).')
    expect(err.requestId).toBe('hdr-id')
  })
})

describe('parseHash', () => {
  it('routes to documents by default and to a valid document id', () => {
    expect(parseHash('')).toEqual({ name: 'documents' })
    const id = '0b5f2c1e-1111-4222-8333-944455556666'
    expect(parseHash(`#/documents/${id}`)).toEqual({ name: 'document', id })
  })
  it('ignores malformed ids', () => {
    expect(parseHash('#/documents/../../etc')).toEqual({ name: 'documents' })
    expect(parseHash('#/documents/<script>')).toEqual({ name: 'documents' })
  })
})
