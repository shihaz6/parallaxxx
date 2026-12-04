import {
  Children,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react'
import ReactMarkdown from 'react-markdown'
import {
  ApiError,
  createResearchJob,
  getBriefingAudio,
  getResearchJob,
  listResearchJobs,
  type JobStatus,
  type MediaItem,
  type ResearchJob,
  type ResearchJobSummary,
  type Source,
} from './api'

const POLL_INTERVAL_MS = 2000
const focus = 'focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#315abb]'
const box = 'rounded-xl border border-[#dedfd7] bg-[#fffefa]'
const tabs = ['Report', 'Sources', 'Claim map', 'Framing'] as const
type View = 'research' | 'compare'
type Tab = (typeof tabs)[number]

function Mark() {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M3 12 12 4l9 8-9 8zM3 12l9-4 9 4-9 4z" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function isActive(status: JobStatus): boolean {
  return status === 'pending' || status === 'running'
}

function toSummary(job: ResearchJob): ResearchJobSummary {
  return { id: job.id, query: job.query, status: job.status, created_at: job.created_at }
}

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

const statusStyles: Record<JobStatus, { label: string; className: string }> = {
  pending: { label: 'Queued', className: 'bg-[#f3ecd9] text-[#6b5319]' },
  running: { label: 'Researching', className: 'bg-[#e4eefb] text-[#2d4f86]' },
  completed: { label: 'Completed', className: 'bg-[#e3f1e8] text-[#24603f]' },
  failed: { label: 'Failed', className: 'bg-[#f9e4e1] text-[#8a2f25]' },
}

function StatusPill({ status }: { status: JobStatus }) {
  const style = statusStyles[status]
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold ${style.className}`}>
      {isActive(status) && <span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden="true" />}
      {style.label}
    </span>
  )
}

function Notice({ tone, children }: { tone: 'error' | 'info'; children: ReactNode }) {
  const className =
    tone === 'error'
      ? 'border-[#e8b9b2] bg-[#fbeeec] text-[#8a2f25]'
      : 'border-[#cad3c7] bg-[#f8f9f3] text-[#374d40]'
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={`rounded-xl border p-4 text-sm leading-6 ${className}`}>
      {children}
    </div>
  )
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

// Lets citation markers in the report open the preview for their source.
const CitationContext = createContext<{ sources: Source[]; open: (number: number) => void }>({
  sources: [],
  open: () => {},
})

function CitationProvider({ sources, children }: { sources: Source[]; children: ReactNode }) {
  const [current, setCurrent] = useState<number | null>(null)
  const open = useCallback((number: number) => setCurrent(number), [])
  const value = useMemo(() => ({ sources, open }), [sources, open])
  const source = current === null ? undefined : sources[current - 1]
  return (
    <CitationContext.Provider value={value}>
      {children}
      {current !== null && source && (
        <SourceDialog number={current} source={source} onClose={() => setCurrent(null)} />
      )}
    </CitationContext.Provider>
  )
}

function SourceDialog({ number, source, onClose }: { number: number; source: Source; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)

  // Escape closes a modal dialog natively and fires onClose. Removing the dialog on unmount
  // is enough cleanup, so no close() call here (StrictMode runs effects twice).
  useEffect(() => {
    ref.current?.showModal()
  }, [])

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="source-dialog-title"
      className={`${box} m-auto w-[min(90vw,34rem)] p-0 text-[#222822] shadow-xl backdrop:bg-black/30`}
    >
      <div className="p-6">
        <div className="flex items-start justify-between gap-4">
          <span className="text-xs font-semibold tracking-[.14em] text-[#385744]">SOURCE {number}</span>
          <button
            type="button"
            onClick={() => ref.current?.close()}
            className={`${focus} min-h-9 rounded-md px-3 text-sm font-semibold text-[#284f3c] hover:bg-[#eef0e7]`}
          >
            Close
          </button>
        </div>
        <h2 id="source-dialog-title" className="mt-3 text-lg font-semibold leading-snug">
          {source.title || source.url}
        </h2>
        <p className="mt-1 text-sm text-[#6b766b]">{hostOf(source.url)}</p>
        <p className="mt-4 text-sm leading-6 text-[#333d34]">
          {source.snippet || 'No preview text is available for this source.'}
        </p>
        <a
          href={source.url}
          target="_blank"
          rel="noreferrer"
          className={`${focus} mt-5 inline-block text-sm font-semibold text-[#284f3c] underline underline-offset-4`}
        >
          Open the source
        </a>
      </div>
    </dialog>
  )
}

const citationPattern = /\[(\d+)\]/g

// Turns [1] or [2][3] in plain text into buttons. Numbers with no matching source stay as text.
function CitedText({ text }: { text: string }) {
  const { sources, open } = useContext(CitationContext)
  const parts: ReactNode[] = []
  let last = 0
  for (const match of text.matchAll(citationPattern)) {
    const number = Number(match[1])
    if (number < 1 || number > sources.length) continue
    const start = match.index ?? 0
    if (start > last) parts.push(text.slice(last, start))
    parts.push(
      <button
        key={`${start}-${number}`}
        type="button"
        onClick={() => open(number)}
        aria-label={`Show source ${number}`}
        className={`${focus} mx-0.5 rounded px-0.5 align-super text-[11px] font-semibold text-[#284f3c] hover:bg-[#eef0e7]`}
      >
        [{number}]
      </button>,
    )
    last = start + match[0].length
  }
  if (last < text.length) parts.push(text.slice(last))
  return <>{parts}</>
}

function withCitations(children: ReactNode): ReactNode {
  return Children.map(children, (child) => (typeof child === 'string' ? <CitedText text={child} /> : child))
}

const markdownComponents = {
  h1: ({ children }: { children?: ReactNode }) => <h2 className="mt-6 font-serif text-3xl tracking-tight">{children}</h2>,
  h2: ({ children }: { children?: ReactNode }) => <h3 className="mt-6 font-serif text-2xl tracking-tight">{children}</h3>,
  h3: ({ children }: { children?: ReactNode }) => <h4 className="mt-5 text-lg font-semibold">{children}</h4>,
  p: ({ children }: { children?: ReactNode }) => (
    <p className="mt-3 text-[15px] leading-7 text-[#333d34]">{withCitations(children)}</p>
  ),
  ul: ({ children }: { children?: ReactNode }) => <ul className="mt-3 list-disc space-y-2 pl-6 text-[15px] leading-7">{children}</ul>,
  li: ({ children }: { children?: ReactNode }) => <li>{withCitations(children)}</li>,
  ol: ({ children }: { children?: ReactNode }) => <ol className="mt-3 list-decimal space-y-2 pl-6 text-[15px] leading-7">{children}</ol>,
  a: ({ href, children }: { href?: string; children?: ReactNode }) => (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className={`${focus} font-medium text-[#284f3c] underline underline-offset-4`}
    >
      {children}
    </a>
  ),
  blockquote: ({ children }: { children?: ReactNode }) => (
    <blockquote className="mt-4 border-l-3 border-[#9db79f] pl-4 text-[#4b584e]">{withCitations(children)}</blockquote>
  ),
  code: ({ children }: { children?: ReactNode }) => (
    <code className="rounded bg-[#eef0e7] px-1.5 py-0.5 font-mono text-[13px]">{children}</code>
  ),
}

function ReportView({ job }: { job: ResearchJob | null }) {
  if (!job) {
    return (
      <Notice tone="info">
        No research yet. Use <strong>New question</strong> to start one.
      </Notice>
    )
  }
  if (isActive(job.status)) {
    return (
      <Notice tone="info">
        Searching the web and reading sources. This page updates automatically when the report is ready.
      </Notice>
    )
  }
  if (job.status === 'failed') {
    return <Notice tone="error">{job.error ?? 'The research job failed.'}</Notice>
  }
  if (!job.report) {
    return <Notice tone="info">The research finished without a report.</Notice>
  }
  return (
    <>
      <h1 className="hidden font-serif text-3xl print:block">{job.query}</h1>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2 print:hidden">
        <ExportButtons job={job} />
      </div>
      <VerificationNotice job={job} />
      <div className={`${box} mb-4 p-4 print:hidden`}>
        <BriefingPlayer key={job.id} jobId={job.id} />
      </div>
      <CitationProvider sources={job.sources}>
        <article className={`${box} p-6 sm:p-8`}>
          <ReactMarkdown components={markdownComponents}>{job.report}</ReactMarkdown>
        </article>
      </CitationProvider>
      {job.sources.length > 0 && (
        <ol className="mt-6 hidden list-decimal space-y-1 pl-6 text-sm print:block">
          {job.sources.map((source, index) => (
            <li key={`${source.url}-${index}`}>
              {source.title || source.url} ({source.url})
            </li>
          ))}
        </ol>
      )}
    </>
  )
}

// The report as Markdown, with a numbered Sources list appended.
function reportMarkdown(job: ResearchJob): string {
  const report = (job.report ?? '').trimEnd()
  if (job.sources.length === 0) return `${report}\n`
  const list = job.sources
    .map((source, index) => {
      const title = (source.title || source.url).replace(/[[\]]/g, (char) => `\\${char}`)
      const url = source.url.replace(/[()\s]/g, (char) => encodeURIComponent(char))
      return `${index + 1}. [${title}](${url})`
    })
    .join('\n')
  return `${report}\n\n## Sources\n\n${list}\n`
}

function fileNameFor(query: string): string {
  const slug = query
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60)
  return `${slug || 'report'}.md`
}

function ExportButtons({ job }: { job: ResearchJob }) {
  function download() {
    const blob = new Blob([reportMarkdown(job)], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = fileNameFor(job.query)
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const button = `${focus} min-h-10 rounded-md border border-[#c9cdbf] bg-white px-3 text-sm font-semibold text-[#284f3c] hover:bg-[#eef0e7]`
  return (
    <>
      <button type="button" onClick={download} className={button}>
        Download Markdown
      </button>
      <button type="button" onClick={() => window.print()} className={button}>
        Print / save as PDF
      </button>
    </>
  )
}

function BriefingPlayer({ jobId }: { jobId: string }) {
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Release the previous audio object when a new one replaces it, and on unmount.
  useEffect(() => {
    return () => {
      if (audioUrl) URL.revokeObjectURL(audioUrl)
    }
  }, [audioUrl])

  async function load() {
    setLoading(true)
    setError(null)
    try {
      const blob = await getBriefingAudio(jobId)
      setAudioUrl(URL.createObjectURL(blob))
    } catch (err) {
      setError(messageOf(err))
    } finally {
      setLoading(false)
    }
  }

  if (audioUrl) {
    return (
      <div>
        <p className="mb-2 text-sm font-semibold text-[#284f3c]">Audio briefing</p>
        <audio controls src={audioUrl} className="w-full" />
      </div>
    )
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        onClick={load}
        disabled={loading}
        className={`${focus} rounded-md border border-[#c9cdbf] bg-white px-3 py-1.5 text-sm font-semibold text-[#284f3c] hover:bg-[#eef0e7] disabled:opacity-60`}
      >
        {loading ? 'Preparing audio…' : 'Listen to the briefing'}
      </button>
      {error && <span className="text-sm text-[#a2362b]">{error}</span>}
    </div>
  )
}

function VerificationNotice({ job }: { job: ResearchJob }) {
  if (job.verified === true) {
    return <Notice tone="info">Every claim in this report was checked against the sources.</Notice>
  }
  if (job.verified === false) {
    return (
      <Notice tone="error">
        <p>Some claims may not be supported by the sources:</p>
        <ul className="mt-2 list-disc pl-5">
          {job.verification_issues.map((issue, index) => (
            <li key={index}>{issue}</li>
          ))}
        </ul>
      </Notice>
    )
  }
  return null
}

function MediaSection({ media }: { media: MediaItem[] }) {
  if (media.length === 0) return null
  return (
    <section className="mt-6">
      <h3 className="mb-3 text-sm font-semibold text-[#284f3c]">Images and videos</h3>
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {media.map((item, index) => (
          <li key={`${item.url}-${index}`} className={`${box} overflow-hidden`}>
            {item.thumbnail_url ? (
              <img src={item.thumbnail_url} alt="" loading="lazy" className="h-36 w-full object-cover bg-[#eef0e7]" />
            ) : (
              <div className="grid h-36 place-items-center bg-[#eef0e7] text-xs text-[#6b766b]">No preview</div>
            )}
            <div className="p-3">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-[#6b766b]">{item.kind}</span>
              <a
                href={item.url}
                target="_blank"
                rel="noreferrer"
                className={`${focus} mt-1 block truncate text-sm font-semibold text-[#284f3c] underline underline-offset-4`}
              >
                {item.title || item.url}
              </a>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

function SourcesView({ job }: { job: ResearchJob | null }) {
  if (!job) return <Notice tone="info">No research selected.</Notice>
  if (job.sources.length === 0) {
    return <Notice tone="info">{isActive(job.status) ? 'Sources will appear as they are found.' : 'No sources were recorded for this question.'}</Notice>
  }
  return (
    <>
      <ol className={`${box} divide-y divide-[#e1e3da]`}>
        {job.sources.map((source, index) => (
          <li key={`${source.url}-${index}`} className="flex gap-4 p-4">
            <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-md bg-[#eef0e7] text-xs font-bold text-[#385744]">
              {index + 1}
            </span>
            <div className="min-w-0">
              <a
                href={source.url}
                target="_blank"
                rel="noreferrer"
                className={`${focus} text-sm font-semibold text-[#284f3c] underline underline-offset-4`}
              >
                {source.title || source.url}
              </a>
              <p className="mt-0.5 truncate text-xs text-[#6b766b]">{source.url}</p>
              {source.snippet && <p className="mt-2 text-sm leading-6 text-[#515a50]">{source.snippet}</p>}
            </div>
          </li>
        ))}
      </ol>
      <MediaSection media={job.media ?? []} />
    </>
  )
}

function confidenceTone(value: number): { label: string; bar: string } {
  if (value >= 0.75) return { label: 'Strong', bar: 'bg-[#387252]' }
  if (value >= 0.4) return { label: 'Partial', bar: 'bg-[#b8862b]' }
  return { label: 'Weak', bar: 'bg-[#a8443a]' }
}

function ClaimMapView({ job }: { job: ResearchJob | null }) {
  if (!job) return <Notice tone="info">No research selected.</Notice>
  if (isActive(job.status)) {
    return <Notice tone="info">The claim map appears once the report is written.</Notice>
  }
  if (job.claims.length === 0) {
    return <Notice tone="info">No claim map was built for this run.</Notice>
  }
  return (
    <div className="space-y-4">
      <p className="text-sm leading-6 text-[#515a50]">
        How strongly the sources support each claim in the report, from 0% (none) to 100% (stated directly).
      </p>
      <ol className={`${box} divide-y divide-[#e1e3da]`}>
        {job.claims.map((claim, index) => {
          const percent = Math.round(claim.confidence * 100)
          const tone = confidenceTone(claim.confidence)
          return (
            <li key={index} className="space-y-3 p-4">
              <p className="text-[15px] leading-7 text-[#333d34]">{claim.text}</p>
              <div className="flex items-center gap-3">
                <div
                  role="meter"
                  aria-label={`Confidence for claim ${index + 1}`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={percent}
                  className="h-2 flex-1 overflow-hidden rounded-full bg-[#eef0e7]"
                >
                  <div className={`h-full rounded-full ${tone.bar}`} style={{ width: `${percent}%` }} />
                </div>
                <span className="w-28 shrink-0 text-right text-sm font-semibold tabular-nums">
                  {percent}% · {tone.label}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {claim.sources.length === 0 ? (
                  <span className="text-xs text-[#6b766b]">No supporting source</span>
                ) : (
                  claim.sources.map((number) => (
                    <span
                      key={number}
                      title={job.sources[number - 1]?.title ?? ''}
                      className="rounded-md bg-[#eef0e7] px-2 py-0.5 text-xs font-semibold text-[#385744]"
                    >
                      [{number}]
                    </span>
                  ))
                )}
              </div>
            </li>
          )
        })}
      </ol>
    </div>
  )
}

// A publisher is the channel name for YouTube sources, or the site host for everything else.
function groupByPublisher(sources: Source[]): { name: string; items: { source: Source; number: number }[] }[] {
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

function FramingView({ job }: { job: ResearchJob | null }) {
  if (!job) return <Notice tone="info">No research selected.</Notice>
  if (job.sources.length === 0) {
    return <Notice tone="info">{isActive(job.status) ? 'Sources will appear as they are found.' : 'No sources were recorded for this question.'}</Notice>
  }
  const groups = groupByPublisher(job.sources)
  return (
    <div className="space-y-4">
      <p className="text-sm leading-6 text-[#515a50]">
        {job.sources.length} {job.sources.length === 1 ? 'source' : 'sources'} from {groups.length}{' '}
        {groups.length === 1 ? 'publisher' : 'publishers'}. Compare how each outlet, channel or site frames the question.
      </p>
      {groups.map((group) => (
        <section key={group.name} className={`${box} p-5`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-base font-semibold">{group.name}</h3>
            <span className="rounded-full bg-[#eef0e7] px-2.5 py-1 text-xs font-semibold text-[#385744]">
              {group.items.length} {group.items.length === 1 ? 'source' : 'sources'}
            </span>
          </div>
          <ul className="mt-3 divide-y divide-[#e1e3da]">
            {group.items.map(({ source, number }) => (
              <li key={`${source.url}-${number}`} className="flex gap-3 py-3">
                <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded-md bg-[#eef0e7] text-xs font-bold text-[#385744]">
                  {number}
                </span>
                <div className="min-w-0">
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer"
                    className={`${focus} text-sm font-semibold text-[#284f3c] underline underline-offset-4`}
                  >
                    {source.title || source.url}
                  </a>
                  {source.snippet && <p className="mt-1 text-sm leading-6 text-[#515a50]">{source.snippet}</p>}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

// One column of the comparison: a question picker, then that question's report.
function CompareColumn({
  label,
  id,
  options,
  onChange,
}: {
  label: string
  id: string
  options: ResearchJobSummary[]
  onChange: (id: string) => void
}) {
  const [job, setJob] = useState<ResearchJob | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setJob(null)
    setError(null)
    if (!id) return
    let cancelled = false
    getResearchJob(id)
      .then((next) => {
        if (!cancelled) setJob(next)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(messageOf(err))
      })
    return () => {
      cancelled = true
    }
  }, [id])

  return (
    <section aria-label={label} className="min-w-0 space-y-4">
      <label className="block">
        <span className="text-xs font-semibold tracking-[.14em] text-[#385744]">{label.toUpperCase()}</span>
        <select
          value={id}
          onChange={(event) => onChange(event.target.value)}
          className={`${focus} mt-2 block min-h-11 w-full rounded-md border border-[#cbd1c7] bg-white px-3 text-sm`}
        >
          <option value="">Choose a completed question</option>
          {options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.query}
            </option>
          ))}
        </select>
      </label>
      {!id ? (
        <Notice tone="info">Pick a completed question to read its report.</Notice>
      ) : error ? (
        <Notice tone="error">{error}</Notice>
      ) : !job ? (
        <Notice tone="info">Loading the report…</Notice>
      ) : (
        <>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <h2 className="font-serif text-2xl leading-tight tracking-tight">{job.query}</h2>
            <StatusPill status={job.status} />
          </div>
          {job.report ? (
            <CitationProvider sources={job.sources}>
              <article className={`${box} p-6`}>
                <ReactMarkdown components={markdownComponents}>{job.report}</ReactMarkdown>
              </article>
            </CitationProvider>
          ) : (
            <Notice tone="info">This question has no report.</Notice>
          )}
        </>
      )}
    </section>
  )
}

// Two completed questions side by side. Only completed jobs are offered in the pickers.
function CompareView({ jobs, initialId }: { jobs: ResearchJobSummary[]; initialId: string | null }) {
  const completed = jobs.filter((item) => item.status === 'completed')
  const [leftId, setLeftId] = useState(() =>
    completed.some((item) => item.id === initialId) ? (initialId as string) : (completed[0]?.id ?? ''),
  )
  const [rightId, setRightId] = useState(() => completed.find((item) => item.id !== leftId)?.id ?? '')

  if (completed.length < 2) {
    return (
      <div className="mt-6">
        <Notice tone="info">Complete at least two research questions to compare them.</Notice>
      </div>
    )
  }

  return (
    <div className="mt-6 grid gap-6 lg:grid-cols-2">
      <CompareColumn label="First question" id={leftId} options={completed} onChange={setLeftId} />
      <CompareColumn label="Second question" id={rightId} options={completed} onChange={setRightId} />
    </div>
  )
}

export default function App() {
  const [jobs, setJobs] = useState<ResearchJobSummary[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [job, setJob] = useState<ResearchJob | null>(null)
  const [tab, setTab] = useState<Tab>('Report')
  const [view, setView] = useState<View>('research')
  const [asking, setAsking] = useState(false)
  const [question, setQuestion] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Load the existing jobs once and open the newest one.
  useEffect(() => {
    let cancelled = false
    listResearchJobs()
      .then((list) => {
        if (cancelled) return
        setJobs(list)
        if (list.length > 0) setActiveId(list[0].id)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(messageOf(err))
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Fetch the active job and keep polling while it is queued or running.
  useEffect(() => {
    if (!activeId) {
      setJob(null)
      return
    }
    let cancelled = false
    let timer: number | undefined

    async function poll() {
      try {
        const next = await getResearchJob(activeId as string)
        if (cancelled) return
        setJob(next)
        setError(null)
        setJobs((prev) => prev.map((item) => (item.id === next.id ? { ...item, status: next.status } : item)))
        if (isActive(next.status)) timer = window.setTimeout(poll, POLL_INTERVAL_MS)
      } catch (err: unknown) {
        if (cancelled) return
        if (err instanceof ApiError && err.status === 404) {
          // The job store is in memory, so a restarted server forgets its jobs.
          setJobs((prev) => prev.filter((item) => item.id !== activeId))
          setActiveId(null)
          setError('That research job is no longer available. The server may have restarted.')
          return
        }
        setError(messageOf(err))
        timer = window.setTimeout(poll, POLL_INTERVAL_MS)
      }
    }

    setJob(null)
    poll()
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [activeId])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const query = question.trim()
    if (!query || submitting) return

    setSubmitting(true)
    setError(null)
    try {
      const created = await createResearchJob(query)
      setJobs((prev) => [toSummary(created), ...prev])
      setJob(created)
      setActiveId(created.id)
      setTab('Report')
      setView('research')
      setQuestion('')
      setAsking(false)
    } catch (err: unknown) {
      setError(messageOf(err))
    } finally {
      setSubmitting(false)
    }
  }

  function selectJob(id: string) {
    setError(null)
    setView('research')
    setTab('Report')
    setActiveId(id)
  }

  const sourceCount = job?.sources.length ?? 0

  return (
    <div className="min-h-screen bg-[#f6f5ef] text-[#222822]">
      <header className="border-b border-[#dedfd7] bg-[#fffefa] print:hidden">
        <div className="mx-auto flex min-h-17 max-w-[1440px] flex-wrap items-center justify-between gap-2 px-5 sm:px-9">
          <div className="flex items-center gap-3">
            <span className="grid size-9 place-items-center rounded-lg bg-[#24382e] text-white">
              <Mark />
            </span>
            <span className="text-xl font-semibold tracking-tight">Parallax</span>
            <span className="ml-2 hidden border-l border-[#dedfd7] pl-4 text-sm text-[#515a50] sm:inline">
              Research workspace
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              className={`${focus} min-h-11 rounded-lg border border-[#c9cdbf] bg-white px-4 text-sm font-medium text-[#284f3c] hover:bg-[#eef0e7]`}
              onClick={() => setView(view === 'compare' ? 'research' : 'compare')}
            >
              {view === 'compare' ? 'Back to research' : 'Compare questions'}
            </button>
            <button
              type="button"
              className={`${focus} min-h-11 rounded-lg bg-[#24382e] px-4 text-sm font-medium text-white`}
              onClick={() => {
                setView('research')
                setAsking(!asking)
              }}
              aria-expanded={asking}
            >
              ＋ New question
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1440px] px-5 pb-12 sm:px-9">
        <section className="relative mt-7 overflow-hidden rounded-2xl border border-[#dadfd4] bg-[#eef0e7] px-6 py-8 sm:px-9 sm:py-10 print:hidden">
          <div className="relative">
            <div className="flex items-center gap-2 text-xs font-semibold tracking-[.16em] text-[#385744]">
              <span className="size-2 rounded-full bg-[#387252]" /> RESEARCH NOTEBOOK
            </div>
            <h1 className="mt-4 max-w-3xl font-serif text-[clamp(2.25rem,5vw,4rem)] leading-[1.04] tracking-[-.045em]">
              {view === 'compare' ? 'Compare two questions' : (job?.query ?? 'Ask a research question')}
            </h1>
            <p className="mt-4 max-w-xl text-sm leading-6 text-[#4b584e]">
              Parallax searches the web, reads the sources it finds, and writes a report with numbered citations.
            </p>
            {job && view === 'research' && (
              <div className="mt-5 flex flex-wrap gap-2">
                <StatusPill status={job.status} />
                <span className="rounded-full border border-[#cad3c7] bg-[#f8f9f3] px-3 py-1.5 text-xs font-medium text-[#374d40]">
                  {job.rounds} {job.rounds === 1 ? 'round' : 'rounds'}
                </span>
                <span className="rounded-full border border-[#cad3c7] bg-[#f8f9f3] px-3 py-1.5 text-xs font-medium text-[#374d40]">
                  {sourceCount} {sourceCount === 1 ? 'source' : 'sources'}
                </span>
              </div>
            )}
          </div>
        </section>

        {asking && view === 'research' && (
          <form className={`${box} mt-4 flex flex-wrap gap-2 p-3 print:hidden`} onSubmit={submit}>
            <input
              autoFocus
              className={`${focus} min-h-11 min-w-0 flex-1 rounded-md border border-[#cbd1c7] px-3 text-sm`}
              aria-label="New research question"
              placeholder="Enter a research question"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              minLength={3}
              maxLength={500}
              required
            />
            <button
              type="submit"
              disabled={submitting}
              className={`${focus} min-h-11 rounded-md bg-[#24382e] px-4 text-sm text-white disabled:opacity-60`}
            >
              {submitting ? 'Starting…' : 'Start research'}
            </button>
          </form>
        )}

        {error && (
          <div className="mt-4 print:hidden">
            <Notice tone="error">{error}</Notice>
          </div>
        )}

        {view === 'compare' && <CompareView jobs={jobs} initialId={activeId} />}

        {view === 'research' && job && (
          <nav aria-label="Research views" className="mt-5 flex flex-wrap gap-x-6 border-b border-[#dadfd4] print:hidden">
            {tabs.map((item) => (
              <button
                key={item}
                aria-pressed={tab === item}
                onClick={() => setTab(item)}
                className={`${focus} min-h-12 border-b-2 px-1 text-sm font-semibold ${
                  tab === item ? 'border-[#355a45] text-[#264735]' : 'border-transparent text-[#515a50]'
                }`}
              >
                {item}
              </button>
            ))}
          </nav>
        )}

        {view === 'research' && (
        <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(255px,310px)] print:block">
          <div className="min-w-0">
            {job && tab === 'Sources' && <SourcesView job={job} />}
            {job && tab === 'Claim map' && <ClaimMapView job={job} />}
            {job && tab === 'Framing' && <FramingView job={job} />}
            {(!job || tab === 'Report') && <ReportView job={job} />}
          </div>

          <aside aria-label="Run details" className={`${box} self-start p-5 print:hidden`}>
            <div className="text-xs font-semibold tracking-[.14em] text-[#385744]">RUN DETAILS</div>
            {job ? (
              <div className="mt-3 space-y-4 text-sm">
                <div>
                  <p className="text-xs text-[#6b766b]">Started</p>
                  <p className="mt-0.5">{formatDate(job.created_at)}</p>
                </div>
                <div>
                  <p className="text-xs text-[#6b766b]">Search queries</p>
                  {job.search_queries.length > 0 ? (
                    <ul className="mt-1 list-disc space-y-1 pl-5 text-[#333d34]">
                      {job.search_queries.map((query) => (
                        <li key={query}>{query}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-0.5 text-[#515a50]">None yet.</p>
                  )}
                </div>
              </div>
            ) : (
              <p className="mt-3 text-sm text-[#515a50]">Details appear here once a question is running.</p>
            )}

            <div className="mt-6 border-t border-[#e1e3da] pt-4">
              <div className="text-xs font-semibold tracking-[.14em] text-[#385744]">RECENT QUESTIONS</div>
              {jobs.length > 0 ? (
                <ul className="mt-3 space-y-1">
                  {jobs.map((item) => (
                    <li key={item.id}>
                      <button
                        aria-pressed={item.id === activeId}
                        onClick={() => selectJob(item.id)}
                        className={`${focus} flex w-full flex-col gap-1 rounded-lg p-2.5 text-left text-sm ${
                          item.id === activeId ? 'bg-[#edf2e9]' : 'hover:bg-[#f6f7f0]'
                        }`}
                      >
                        <span className="line-clamp-2 font-medium">{item.query}</span>
                        <span className="text-xs text-[#6b766b]">{statusStyles[item.status].label}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-3 text-sm text-[#515a50]">No questions yet.</p>
              )}
            </div>
          </aside>
        </div>
        )}
      </main>
    </div>
  )
}
