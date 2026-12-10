import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

export type Row = Record<string, unknown>
export interface Job { phase: string; seconds: Record<string, number> }
export interface Dataset {
  id: string; name: string; state: string; code?: string; sheets: string[]; sheet: number
  profile_revision: string | null; job?: Job
  metadata: { rows: number; columns: number; file_bytes: number; fingerprint: string }
}
export interface Run {
  id: string; dataset_id: string; state: string; revision: string | null; mode: string; created: string
  ledger_id: string | null; profile_revision: string; job?: Job; code?: string
  parent_run_id?: string | null
}
export interface Dimension { score: number | null; violations: number; assessed: number }
export interface Profile {
  overall_score: number | null; findings: number; filtered_findings: number; quality: Record<string, Dimension>
  categories: Record<string, number>; severity: Record<string, number>; issues: Row[]; columns: Row[]
  warnings: string[]; exact_duplicate_rows: number
}
export interface Plan {
  plan: (Row & { id: string; tool: string })[]
  reviews: { operation: string; decision: string }[]
  requests: (Row & { operation_id: string })[]
  previews: (Row & { operation_id: string; risk: string; evidence: Row[]; affected_rows: number })[]
  column_names: Record<string, string>
  planning_source: string; mode: string; decisions: Row[]; findings: Record<string, Row>
  attempts: Row[]; planning_seconds: number; generation_requests: number
}
export interface History {
  integrity_verified: boolean; operations: Row[]; masked_changes: Row[]; validation: Row[]
  quality: (Row & { before: Record<string, number | null>; after: Record<string, number | null> })[]
  execution: (Row & { statuses: Record<string, string> })[]
  rollback: { availability: string } | null
  follow_up_available?: boolean
}
export const hostedDemo = import.meta.env.VITE_DATACLEAN_HOSTED === '1'
export interface UploadLimits {
  upload_limit_bytes: number; row_limit: number; column_limit: number
  worksheet_limit: number; worksheet_cell_limit: number; workbook_cell_limit: number
}
export const fileSize = (bytes: number) => bytes >= 1024 * 1024 ? `${bytes / (1024 * 1024)} MiB` : `${bytes / 1024} KiB`
export function useUploadLimits() {
  return useApi<UploadLimits>(hostedDemo ? '/upload-limits' : undefined)
}
export const sessionExpired = 'dataclean-demo-expired'
const headers = { 'X-DataClean-Client': 'workspace' }
function checkSession(status: number) {
  if (hostedDemo && status === 401) window.dispatchEvent(new Event(sessionExpired))
}
async function check(response: Response) {
  if (!response.ok) {
    checkSession(response.status)
    const body = await response.json().catch(() => null)
    throw new Error(body?.error?.message || `Request failed (${response.status}).`)
  }
  return response
}
export function url(path: string, params: Record<string, string | number | boolean | undefined> = {}) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([name, value]) => {
    if (value !== undefined && value !== '') query.set(name, String(value))
  })
  return path + (query.size ? '?' + query : '')
}
export async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  return (await check(await fetch('/api' + path, { headers, signal }))).json()
}
export async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return (await check(await fetch('/api' + path, {
    method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  }))).json()
}
export function upload(file: File, sheet: number, progress: (value: number) => void, hostedLimit?: number) {
  const limit = hostedLimit ?? 32 * 1024 * 1024
  return new Promise<Dataset>((resolve, reject) => {
    if (!/\.(csv|xlsx)$/i.test(file.name) || file.size === 0 || file.size > limit) {
      reject(new Error(`Choose a nonempty CSV or XLSX file up to ${fileSize(limit)}.`))
      return
    }
    const request = new XMLHttpRequest()
    request.open('POST', '/api' + url('/datasets', { name: file.name, sheet }))
    request.responseType = 'json'
    request.timeout = 65000
    request.setRequestHeader('X-DataClean-Client', 'workspace')
    request.setRequestHeader('Content-Type', 'application/octet-stream')
    request.upload.onprogress = event => { if (event.lengthComputable) progress(event.loaded / event.total) }
    request.onerror = () => reject(new Error('Upload connection failed. Refresh datasets before retrying.'))
    request.ontimeout = () => reject(new Error(hostedDemo
      ? 'The demo may still be waking up or validating the file. Check your datasets before retrying.'
      : 'Upload connection failed. Refresh datasets before retrying.'))
    request.onload = () => {
      checkSession(request.status)
      if (request.status === 201) resolve(request.response)
      else reject(new Error(request.response?.error?.message || 'Upload failed.'))
    }
    request.send(file)
  })
}
export async function reportBlob(path: string, signal?: AbortSignal) {
  const response = await check(await fetch('/api' + path, { headers, signal }))
  return response.blob()
}
export async function download(path: string, kind: string) {
  const object = URL.createObjectURL(await reportBlob(path))
  const link = document.createElement('a')
  link.href = object
  const format = kind.endsWith('-pdf') ? 'pdf' : kind.startsWith('xlsx') || kind.endsWith('-xlsx') ? 'xlsx' : kind === 'csv' ? 'csv' : 'json'
  link.download = `dataclean-${kind.replace(/-(?:pdf|xlsx)$/, '')}.${format}`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(object), 30000)
}
const pending = new Set(['queued', 'profiling', 'planning', 'executing', 'evaluating'])
export const activeJob = (state?: string) => pending.has(state || '')
export function useApi<T>(path?: string, poll = false, revision?: string | null) {
  return useQuery({
    queryKey: [path, revision], enabled: Boolean(path), queryFn: ({ signal }) => get<T>(path!, signal),
    refetchInterval: query => poll && activeJob((query.state.data as Run | undefined)?.state) ? 1000 : false,
  })
}
export function useAction() {
  const cache = useQueryClient()
  const lock = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function act(work: () => Promise<unknown>, refresh = true) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try { await work() }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Action failed.') }
    finally {
      if (refresh) await cache.invalidateQueries()
      lock.current = false
      setBusy(false)
    }
  }
  return { busy, error, act }
}
