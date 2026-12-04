// Client for the research API (see app/routers/research.py in the backend).
// In development, Vite proxies /api to the backend, so the base URL stays empty.
// Set VITE_API_BASE_URL to call a backend on another origin.

export type JobStatus = 'pending' | 'running' | 'completed' | 'failed'

export interface Source {
  title: string
  url: string
  snippet: string
  // Who published the source. Set for YouTube sources to the channel name; null otherwise.
  publisher: string | null
}

export interface Claim {
  text: string
  // 0 to 1: how well the sources support the claim
  confidence: number
  // 1-based source numbers, matching the report's citations
  sources: number[]
}

export interface ResearchJob {
  id: string
  query: string
  status: JobStatus
  created_at: string
  updated_at: string
  rounds: number
  search_queries: string[]
  sources: Source[]
  report: string | null
  claims: Claim[]
  media: MediaItem[]
  // null when the report was not checked, true when every claim is supported, false otherwise
  verified: boolean | null
  verification_issues: string[]
  error: string | null
}

export interface MediaItem {
  kind: 'image' | 'video'
  title: string
  url: string
  thumbnail_url: string | null
  engine: string
}

export interface ResearchJobSummary {
  id: string
  query: string
  status: JobStatus
  created_at: string
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
// Set VITE_API_KEY to the backend's API_KEY when the backend requires one.
const API_KEY: string = import.meta.env.VITE_API_KEY ?? ''

function messageFromDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail
  // FastAPI validation errors return a list of { msg, ... } objects.
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item && typeof item.msg === 'string' ? item.msg : null))
      .filter((msg): msg is string => msg !== null)
    return messages.length ? messages.join('. ') : null
  }
  return null
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...(API_KEY ? { 'X-API-Key': API_KEY } : {}),
        ...init?.headers,
      },
    })
  } catch {
    throw new ApiError('Could not reach the research server. Check that the backend is running.', 0)
  }

  if (!response.ok) {
    let message = `Request failed with status ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      message = messageFromDetail(body.detail) ?? message
    } catch {
      // Keep the generic message when the error body is not JSON.
    }
    throw new ApiError(message, response.status)
  }

  return (await response.json()) as T
}

export function createResearchJob(query: string): Promise<ResearchJob> {
  return request<ResearchJob>('/api/research', {
    method: 'POST',
    body: JSON.stringify({ query }),
  })
}

export function getResearchJob(id: string): Promise<ResearchJob> {
  return request<ResearchJob>(`/api/research/${encodeURIComponent(id)}`)
}

// Fetched as a blob, not an <audio> src, so the X-API-Key header can be sent.
export async function getBriefingAudio(id: string): Promise<Blob> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}/api/research/${encodeURIComponent(id)}/briefing.wav`, {
      headers: API_KEY ? { 'X-API-Key': API_KEY } : {},
    })
  } catch {
    throw new ApiError('Could not reach the research server.', 0)
  }
  if (!response.ok) {
    let message = `Audio briefing failed with status ${response.status}`
    try {
      const body = (await response.json()) as { detail?: unknown }
      message = messageFromDetail(body.detail) ?? message
    } catch {
      // keep the default message
    }
    throw new ApiError(message, response.status)
  }
  return response.blob()
}

export function listResearchJobs(): Promise<ResearchJobSummary[]> {
  return request<ResearchJobSummary[]>('/api/research')
}
