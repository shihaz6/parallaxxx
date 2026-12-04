import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { BriefingPlayer } from './App'

describe('BriefingPlayer', () => {
  it('shows the Listen button before any audio is requested', () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    render(<BriefingPlayer jobId="job-1" />)

    expect(screen.getByRole('button', { name: 'Listen to the briefing' })).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('reports the API error text when the briefing request fails', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'Speech service rate limit reached.' }), { status: 429 })),
    )

    render(<BriefingPlayer jobId="job-1" />)
    await user.click(screen.getByRole('button', { name: 'Listen to the briefing' }))

    expect(await screen.findByText('Speech service rate limit reached.')).toBeTruthy()
    // The button stays available so the user can try again.
    expect(screen.getByRole('button', { name: 'Listen to the briefing' })).toBeTruthy()
  })

  it('falls back to the status code when the error body has no detail', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('fetch', vi.fn(async () => new Response('oops', { status: 500 })))

    render(<BriefingPlayer jobId="job-1" />)
    await user.click(screen.getByRole('button', { name: 'Listen to the briefing' }))

    expect(await screen.findByText('Audio briefing failed with status 500')).toBeTruthy()
  })
})
