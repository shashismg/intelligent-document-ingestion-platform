import type {
  ChunkList,
  DocumentDetail,
  DocumentList,
  Job,
  Me,
  Metrics,
  TokenResponse,
  UploadPolicy,
  UploadResponse,
} from './types'

const API_BASE = '/api/v1'

/** An error returned by the API, carrying the server's safe message and request ID. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string; request_id?: string | null }
}

export function toApiError(status: number, body: unknown, headerRequestId: string | null): ApiError {
  const env = (typeof body === 'object' && body !== null ? body : {}) as ErrorEnvelope
  const code = env.error?.code ?? (status === 0 ? 'NETWORK_ERROR' : 'HTTP_ERROR')
  const message =
    env.error?.message ??
    (status === 0
      ? 'Could not reach the server. Check your connection and try again.'
      : `Request failed (HTTP ${status}).`)
  return new ApiError(status, code, message, env.error?.request_id ?? headerRequestId)
}

async function request<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  let resp: Response
  try {
    resp = await fetch(`${API_BASE}${path}`, { ...init, headers })
  } catch {
    throw toApiError(0, null, null)
  }
  const body: unknown = await resp.json().catch(() => null)
  if (!resp.ok) throw toApiError(resp.status, body, resp.headers.get('x-request-id'))
  return body as T
}

export const api = {
  login(email: string, password: string): Promise<TokenResponse> {
    return request('/auth/login', null, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
  },
  me: (token: string) => request<Me>('/auth/me', token),
  uploadPolicy: (token: string) => request<UploadPolicy>('/upload-policy', token),
  listDocuments(token: string, limit = 50, offset = 0): Promise<DocumentList> {
    return request(`/documents?limit=${limit}&offset=${offset}`, token)
  },
  getDocument: (token: string, id: string) =>
    request<DocumentDetail>(`/documents/${encodeURIComponent(id)}`, token),
  listChunks: (token: string, id: string, limit: number, offset: number) =>
    request<ChunkList>(`/documents/${encodeURIComponent(id)}/chunks?limit=${limit}&offset=${offset}`, token),
  retryDocument: (token: string, id: string) =>
    request<Job>(`/documents/${encodeURIComponent(id)}/retry`, token, { method: 'POST' }),
  cancelDocument: (token: string, id: string) =>
    request<Job>(`/documents/${encodeURIComponent(id)}/cancel`, token, { method: 'POST' }),
  deleteDocument: (token: string, id: string) =>
    request<null>(`/documents/${encodeURIComponent(id)}`, token, { method: 'DELETE' }),
  metrics: (token: string, days: number) => request<Metrics>(`/metrics?days=${days}`, token),
}

export interface UploadProgress {
  loaded: number
  total: number
}

/**
 * Upload files in one multipart request. XMLHttpRequest is used (not fetch) because it
 * reports real bytes sent, so the progress bar shows measured progress, not an estimate.
 */
export function uploadFiles(
  token: string,
  files: File[],
  onProgress: (p: UploadProgress) => void,
  signal?: AbortSignal,
): Promise<UploadResponse> {
  return new Promise((resolve, reject) => {
    const form = new FormData()
    for (const file of files) form.append('files', file, file.name)
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE}/documents`)
    xhr.setRequestHeader('Authorization', `Bearer ${token}`)
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress({ loaded: e.loaded, total: e.total })
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response as UploadResponse)
      else reject(toApiError(xhr.status, xhr.response, xhr.getResponseHeader('x-request-id')))
    }
    xhr.onerror = () => reject(toApiError(0, null, null))
    xhr.onabort = () => reject(new ApiError(0, 'ABORTED', 'Upload cancelled.', null))
    signal?.addEventListener('abort', () => xhr.abort())
    xhr.send(form)
  })
}
