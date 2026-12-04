import type { ResearchJob, Source } from '../api'

// Pure helpers for the report, sources and claim views. Kept free of React so they can be unit tested.

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

// The report as Markdown, with a numbered Sources list appended.
export function reportMarkdown(job: ResearchJob): string {
  const report = (job.report ?? '').trimEnd()
  if (job.sources.length === 0) return `${report}\n`
  const list = job.sources
    .map((source, index) => {
      const title = (source.title || source.url).replace(/[[\]]/g, (char) => `\\${char}`)
      // encodeURIComponent leaves parentheses alone, and a bare ) would end the Markdown link early.
      const url = source.url.replace(/[()\s]/g, (char) => (char === '(' ? '%28' : char === ')' ? '%29' : encodeURIComponent(char)))
      return `${index + 1}. [${title}](${url})`
    })
    .join('\n')
  return `${report}\n\n## Sources\n\n${list}\n`
}

export function fileNameFor(query: string): string {
  const slug = query
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60)
  return `${slug || 'report'}.md`
}

export function confidenceTone(value: number): { label: string; bar: string } {
  if (value >= 0.75) return { label: 'Strong', bar: 'bg-[#387252]' }
  if (value >= 0.4) return { label: 'Partial', bar: 'bg-[#b8862b]' }
  return { label: 'Weak', bar: 'bg-[#a8443a]' }
}

// A publisher is the channel name for YouTube sources, or the site host for everything else.
export function groupByPublisher(sources: Source[]): { name: string; items: { source: Source; number: number }[] }[] {
  const groups = new Map<string, { name: string; items: { source: Source; number: number }[] }>()
  sources.forEach((source, index) => {
    const name = source.publisher?.trim() || hostOf(source.url)
    const key = name.toLowerCase()
    const group = groups.get(key) ?? { name, items: [] }
    group.items.push({ source, number: index + 1 })
    groups.set(key, group)
  })
  return [...groups.values()].sort(
    (a, b) => b.items.length - a.items.length || a.name.localeCompare(b.name),
  )
}
