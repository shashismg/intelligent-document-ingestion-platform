import type { UploadPolicy } from '../api/types'
import { formatBytes } from './format'

export interface FileCheck {
  file: File
  problem: string | null
}

export function extensionOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot).toLowerCase() : ''
}

/**
 * Quick client-side checks for immediate feedback. The server validates everything
 * again (including the real file type); these checks are a convenience only.
 */
export function checkFiles(files: File[], policy: UploadPolicy): FileCheck[] {
  return files.map((file) => {
    const ext = extensionOf(file.name)
    if (!policy.allowed_extensions.includes(ext)) {
      return {
        file,
        problem: `Unsupported file type ${ext || '(no extension)'}. Allowed: ${policy.allowed_extensions.join(', ')}`,
      }
    }
    if (file.size === 0) return { file, problem: 'The file is empty.' }
    if (file.size > policy.max_file_bytes) {
      return { file, problem: `Larger than the ${formatBytes(policy.max_file_bytes)} limit.` }
    }
    return { file, problem: null }
  })
}
