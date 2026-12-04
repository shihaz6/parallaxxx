import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ClaimMapView } from './App'
import type { Claim, ResearchJob } from './api'

function jobWithClaims(claims: Claim[]): ResearchJob {
  return {
    id: 'job-1',
    query: 'history of the printing press',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    rounds: 1,
    search_queries: [],
    sources: [{ title: 'Source one', url: 'https://example.org/1', snippet: '', publisher: null }],
    report: 'Report text.',
    claims,
    media: [],
    verified: null,
    verification_issues: [],
    error: null,
  }
}

describe('ClaimMapView confidence tones', () => {
  it('labels 0.75 as Strong, 0.4 as Partial and 0.39 as Weak', () => {
    render(
      <ClaimMapView
        job={jobWithClaims([
          { text: 'Strong claim', confidence: 0.75, sources: [1] },
          { text: 'Partial claim', confidence: 0.4, sources: [1] },
          { text: 'Weak claim', confidence: 0.39, sources: [] },
        ])}
      />,
    )

    expect(screen.getByText('75% · Strong')).toBeTruthy()
    expect(screen.getByText('40% · Partial')).toBeTruthy()
    expect(screen.getByText('39% · Weak')).toBeTruthy()
  })

  it('exposes the rounded percentage on each confidence meter', () => {
    render(<ClaimMapView job={jobWithClaims([{ text: 'A claim', confidence: 0.8, sources: [1] }])} />)

    const meter = screen.getByRole('meter', { name: 'Confidence for claim 1' })
    expect(meter.getAttribute('aria-valuenow')).toBe('80')
  })

  it('shows the supporting source numbers and a note when there are none', () => {
    render(
      <ClaimMapView
        job={jobWithClaims([
          { text: 'Sourced', confidence: 0.9, sources: [1] },
          { text: 'Unsourced', confidence: 0.1, sources: [] },
        ])}
      />,
    )

    expect(screen.getByText('[1]')).toBeTruthy()
    expect(screen.getByText('No supporting source')).toBeTruthy()
  })
})
