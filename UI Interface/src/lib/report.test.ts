import { describe, expect, it } from 'vitest'
import type { ResearchJob, Source } from '../api'
import { confidenceTone, fileNameFor, groupByPublisher, hostOf, reportMarkdown } from './report'

function source(overrides: Partial<Source> = {}): Source {
  return { title: 'A source', url: 'https://example.com/page', snippet: '', publisher: null, ...overrides }
}

function job(overrides: Partial<ResearchJob> = {}): ResearchJob {
  return {
    id: 'job-1',
    query: 'history of the printing press',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    rounds: 1,
    search_queries: [],
    sources: [],
    report: 'The press spread quickly [1].',
    claims: [],
    media: [],
    verified: null,
    verification_issues: [],
    error: null,
    ...overrides,
  }
}

describe('reportMarkdown', () => {
  it('returns the report followed by a numbered Sources section with links', () => {
    const markdown = reportMarkdown(
      job({
        report: 'First paragraph [1].\n\nSecond paragraph [2].\n',
        sources: [
          source({ title: 'Gutenberg history', url: 'https://example.org/gutenberg' }),
          source({ title: 'Press timeline', url: 'https://example.org/timeline' }),
        ],
      }),
    )

    expect(markdown).toBe(
      'First paragraph [1].\n\nSecond paragraph [2].\n\n## Sources\n\n' +
        '1. [Gutenberg history](https://example.org/gutenberg)\n' +
        '2. [Press timeline](https://example.org/timeline)\n',
    )
  })

  it('falls back to the URL as the link text when a source has no title', () => {
    const markdown = reportMarkdown(job({ sources: [source({ title: '', url: 'https://example.org/a' })] }))
    expect(markdown).toContain('1. [https://example.org/a](https://example.org/a)')
  })

  it('escapes brackets in titles and encodes spaces and parentheses in URLs', () => {
    const markdown = reportMarkdown(
      job({ sources: [source({ title: 'Notes [draft]', url: 'https://example.org/a (b)' })] }),
    )
    expect(markdown).toContain('1. [Notes \\[draft\\]](https://example.org/a%20%28b%29)')
  })

  it('omits the Sources section when the job has no sources', () => {
    expect(reportMarkdown(job({ report: 'Only the report.\n\n\n' }))).toBe('Only the report.\n')
  })
})

describe('fileNameFor', () => {
  it('slugifies the question into a Markdown file name', () => {
    expect(fileNameFor('History of the Printing Press, in Europe!')).toBe('history-of-the-printing-press-in-europe.md')
  })

  it('uses a generic name when the question has no letters or digits', () => {
    expect(fileNameFor('???')).toBe('report.md')
  })
})

describe('hostOf', () => {
  it('strips a leading www. from the host', () => {
    expect(hostOf('https://www.bbc.co.uk/news/article')).toBe('bbc.co.uk')
  })

  it('keeps other subdomains', () => {
    expect(hostOf('https://en.wikipedia.org/wiki/Printing')).toBe('en.wikipedia.org')
  })

  it('returns the input unchanged when it is not a URL', () => {
    expect(hostOf('not a url')).toBe('not a url')
  })
})

describe('groupByPublisher', () => {
  it('uses the YouTube channel name as the publisher when one is set', () => {
    const groups = groupByPublisher([
      source({ url: 'https://www.youtube.com/watch?v=abc', publisher: 'History Hit' }),
      source({ url: 'https://www.youtube.com/watch?v=def', publisher: 'History Hit' }),
    ])

    expect(groups).toHaveLength(1)
    expect(groups[0].name).toBe('History Hit')
    expect(groups[0].items.map((item) => item.number)).toEqual([1, 2])
  })

  it('falls back to the host, without www., when there is no publisher', () => {
    const groups = groupByPublisher([source({ url: 'https://www.example.com/a' })])
    expect(groups[0].name).toBe('example.com')
  })

  it('treats a blank publisher as missing', () => {
    const groups = groupByPublisher([source({ url: 'https://www.example.com/a', publisher: '   ' })])
    expect(groups[0].name).toBe('example.com')
  })

  it('keeps the original 1-based source numbers and sorts larger groups first', () => {
    const groups = groupByPublisher([
      source({ url: 'https://one.example/a' }),
      source({ url: 'https://two.example/b' }),
      source({ url: 'https://two.example/c' }),
    ])

    expect(groups.map((group) => group.name)).toEqual(['two.example', 'one.example'])
    expect(groups[0].items.map((item) => item.number)).toEqual([2, 3])
    expect(groups[1].items.map((item) => item.number)).toEqual([1])
  })
})

describe('confidenceTone', () => {
  it('is Strong at 0.75 and above', () => {
    expect(confidenceTone(0.75).label).toBe('Strong')
    expect(confidenceTone(1).label).toBe('Strong')
  })

  it('is Partial from 0.4 up to just below 0.75', () => {
    expect(confidenceTone(0.4).label).toBe('Partial')
    expect(confidenceTone(0.74).label).toBe('Partial')
  })

  it('is Weak below 0.4', () => {
    expect(confidenceTone(0.39).label).toBe('Weak')
    expect(confidenceTone(0).label).toBe('Weak')
  })
})
