import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { VerificationNotice } from './App'
import type { ResearchJob } from './api'

function jobWith(verified: boolean | null, verification_issues: string[] = []): ResearchJob {
  return {
    id: 'job-1',
    query: 'history of the printing press',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    rounds: 1,
    search_queries: [],
    sources: [],
    report: 'Report text.',
    claims: [],
    media: [],
    verified,
    verification_issues,
    error: null,
  }
}

describe('VerificationNotice', () => {
  it('renders nothing when the report was not checked', () => {
    const { container } = render(<VerificationNotice job={jobWith(null)} />)
    expect(container.innerHTML).toBe('')
  })

  it('shows the success line when every claim is supported', () => {
    render(<VerificationNotice job={jobWith(true)} />)

    expect(screen.getByRole('status').textContent).toBe('Every claim in this report was checked against the sources.')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows the warning and each verification issue when a claim is not supported', () => {
    render(
      <VerificationNotice
        job={jobWith(false, ['The date 1450 is not in the sources.', 'The city is not named.'])}
      />,
    )

    const alert = screen.getByRole('alert')
    expect(alert.textContent).toContain('Some claims may not be supported by the sources:')
    const items = alert.querySelectorAll('li')
    expect([...items].map((item) => item.textContent)).toEqual([
      'The date 1450 is not in the sources.',
      'The city is not named.',
    ])
  })
})
