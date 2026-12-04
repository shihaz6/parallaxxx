import { afterEach, describe, expect, it, vi } from 'vitest'

// api.ts reads VITE_API_KEY once at import time, so each test loads a fresh copy of the module.
async function loadApi(apiKey: string) {
  vi.resetModules()
  vi.stubEnv('VITE_API_KEY', apiKey)
  return import('./api')
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function mockFetch(response: Response | Error) {
  const fetchMock = vi.fn(async (_input: string, _init?: RequestInit): Promise<Response> => {
    if (response instanceof Error) throw response
    return response.clone()
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function headersOf(fetchMock: ReturnType<typeof mockFetch>, call = 0): Record<string, string> {
  const init = fetchMock.mock.calls[call]?.[1]
  return (init?.headers ?? {}) as Record<string, string>
}

describe('API client X-API-Key header', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('sends X-API-Key on JSON requests when VITE_API_KEY is set', async () => {
    const { listResearchJobs } = await loadApi('test-key-123')
    const fetchMock = mockFetch(jsonResponse([]))

    await listResearchJobs()

    expect(headersOf(fetchMock)['X-API-Key']).toBe('test-key-123')
    expect(headersOf(fetchMock)['Content-Type']).toBe('application/json')
  })

  it('omits X-API-Key on JSON requests when VITE_API_KEY is empty', async () => {
    const { listResearchJobs } = await loadApi('')
    const fetchMock = mockFetch(jsonResponse([]))

    await listResearchJobs()

    expect(headersOf(fetchMock)).not.toHaveProperty('X-API-Key')
  })

  it('sends X-API-Key on the briefing audio request when VITE_API_KEY is set', async () => {
    const { getBriefingAudio } = await loadApi('test-key-123')
    const fetchMock = mockFetch(new Response(new Blob(['wav'], { type: 'audio/wav' }), { status: 200 }))

    await getBriefingAudio('job-1')

    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/research/job-1/briefing.wav')
    expect(headersOf(fetchMock)['X-API-Key']).toBe('test-key-123')
  })

  it('omits X-API-Key on the briefing audio request when VITE_API_KEY is empty', async () => {
    const { getBriefingAudio } = await loadApi('')
    const fetchMock = mockFetch(new Response(new Blob(['wav'], { type: 'audio/wav' }), { status: 200 }))

    await getBriefingAudio('job-1')

    expect(headersOf(fetchMock)).not.toHaveProperty('X-API-Key')
  })
})

describe('API client errors', () => {
  it('reports the FastAPI detail string when a request fails', async () => {
    const { createResearchJob, ApiError } = await loadApi('')
    mockFetch(jsonResponse({ detail: 'Query is too long.' }, 422))

    const error = await createResearchJob('x').catch((err: unknown) => err)

    expect(error).toBeInstanceOf(ApiError)
    expect((error as InstanceType<typeof ApiError>).message).toBe('Query is too long.')
    expect((error as InstanceType<typeof ApiError>).status).toBe(422)
  })

  it('tells the user the server cannot be reached when fetch throws', async () => {
    const { listResearchJobs } = await loadApi('')
    mockFetch(new TypeError('Failed to fetch'))

    await expect(listResearchJobs()).rejects.toThrow('Could not reach the research server.')
  })
})
