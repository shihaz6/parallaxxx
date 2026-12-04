import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ReportView } from './App'
import type { ResearchJob } from './api'

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

function completedJob(overrides: Partial<ResearchJob> = {}): ResearchJob {
  return {
    id: 'job-1',
    query: 'history of the printing press',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    rounds: 1,
    search_queries: [],
    sources: [
      { title: 'Gutenberg history', url: 'https://www.example.org/gutenberg', snippet: 'Moveable type in Mainz.', publisher: null },
      { title: 'Press timeline', url: 'https://timeline.example/press', snippet: '', publisher: null },
    ],
    report: 'Movable type appeared in Mainz [1]. It spread across Europe [2] and beyond [9] or [0].',
    claims: [],
    media: [],
    verified: null,
    verification_issues: [],
    error: null,
    ...overrides,
  }
}

describe('ReportView citations', () => {
  it('turns in-range citation markers into buttons and leaves out-of-range numbers as text', () => {
    render(<ReportView job={completedJob()} />)

    expect(screen.getByRole('button', { name: 'Show source 1' }).textContent).toBe('[1]')
    expect(screen.getByRole('button', { name: 'Show source 2' }).textContent).toBe('[2]')
    expect(screen.queryByRole('button', { name: 'Show source 9' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Show source 0' })).toBeNull()

    const article = screen.getByRole('article')
    expect(article.textContent).toContain('beyond [9] or [0].')
  })

  it('opens the source preview for a clicked marker and closes it with Escape', async () => {
    const user = userEvent.setup()
    render(<ReportView job={completedJob()} />)

    await user.click(screen.getByRole('button', { name: 'Show source 2' }))

    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('SOURCE 2'))
    expect(within(dialog).getByRole('heading', { name: 'Press timeline' }))
    expect(within(dialog).getByText('timeline.example'))
    expect(within(dialog).getByText('No preview text is available for this source.'))

    fireEvent.keyDown(dialog, { key: 'Escape' })

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('closes the source preview with the Close button and shows the snippet when there is one', async () => {
    const user = userEvent.setup()
    render(<ReportView job={completedJob()} />)

    await user.click(screen.getByRole('button', { name: 'Show source 1' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Moveable type in Mainz.'))
    expect(within(dialog).getByRole('link', { name: 'Open the source' }).getAttribute('href')).toBe('https://www.example.org/gutenberg')

    await user.click(within(dialog).getByRole('button', { name: 'Close' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

describe('ReportView export', () => {
  it('downloads the report as Markdown with a Sources list of numbered links', async () => {
    // jsdom has no object URLs, so capture the Blob that the download button creates.
    const blobs: Blob[] = []
    const createObjectURL = vi.fn((blob: Blob) => {
      blobs.push(blob)
      return 'blob:test'
    })
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() })
    try {
      const user = userEvent.setup()
      render(<ReportView job={completedJob()} />)

      await user.click(screen.getByRole('button', { name: 'Download Markdown' }))

      expect(blobs).toHaveLength(1)
      const text = await readBlob(blobs[0])
      expect(text).toContain('Movable type appeared in Mainz [1].')
      expect(text).toContain('## Sources')
      expect(text).toContain('1. [Gutenberg history](https://www.example.org/gutenberg)')
      expect(text).toContain('2. [Press timeline](https://timeline.example/press)')
    } finally {
      Reflect.deleteProperty(URL, 'createObjectURL')
      Reflect.deleteProperty(URL, 'revokeObjectURL')
    }
  })

  it('offers print and Markdown download actions', () => {
    render(<ReportView job={completedJob()} />)
    expect(screen.getByRole('button', { name: 'Print / save as PDF' }))
    expect(screen.getByRole('button', { name: 'Download Markdown' }))
  })
})
