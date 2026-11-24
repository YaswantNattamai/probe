import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  IconArrowLeft, IconArrowRight, IconBook, IconCheck, IconCopy, IconQuote, IconRefresh, IconShare, IconSparkles,
} from '../icons'
import { api } from '../lib/api'
import { DIMENSIONS, INTERVIEW_TYPES, type Dimension, type ModelAnswer, type PracticeOut, type ReportOut, type SessionDetail } from '../lib/types'
import {
  Alert, Badge, Button, Card, Dialog, Logo, PageHeader, SectionTitle, Spinner, TextArea, useTitle, useToast,
} from '../ui'
import { PracticeBox } from './Practice'

const LABEL: Record<Dimension, string> = {
  clarity: 'Clarity', depth: 'Depth', ownership: 'Ownership', impact: 'Impact', structure: 'Structure',
}
const DIM_HINT: Record<Dimension, string> = {
  clarity: 'Easy to follow',
  depth: 'Beyond the surface',
  ownership: 'Your own decisions',
  impact: 'Results and metrics',
  structure: 'Problem → approach → result',
}

function rating(score: number | null): { label: string; tone: 'green' | 'blue' | 'amber' | 'red' | 'neutral' } {
  if (score === null) return { label: 'Not enough evidence', tone: 'neutral' }
  if (score >= 4.5) return { label: 'Excellent', tone: 'green' }
  if (score >= 3.5) return { label: 'Strong', tone: 'green' }
  if (score >= 2.5) return { label: 'Developing', tone: 'blue' }
  if (score >= 1.5) return { label: 'Needs work', tone: 'amber' }
  return { label: 'Just getting started', tone: 'amber' }
}

function ScoreRing({ value }: { value: number | null }) {
  const r = 52, c = 2 * Math.PI * r
  const frac = value === null ? 0 : value / 5
  return (
    <div className="relative h-36 w-36 shrink-0">
      <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90" role="img" aria-label={`Overall score ${value ?? 'not scored'} out of 5`}>
        <circle cx="60" cy="60" r={r} fill="none" strokeWidth="10" style={{ stroke: 'var(--chart-track)' }} />
        <circle cx="60" cy="60" r={r} fill="none" strokeWidth="10" strokeLinecap="round"
          style={{ stroke: 'var(--chart-series)', strokeDasharray: c, strokeDashoffset: c * (1 - frac), transition: 'stroke-dashoffset 700ms ease-out' }} />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="text-3xl font-semibold tabular-nums tracking-tight">{value ?? '–'}</span>
        <span className="text-xs text-slate-500 dark:text-slate-400">out of 5</span>
      </div>
    </div>
  )
}

// One magnitude, one hue (sequential blue); value printed beside each bar in text ink.
function ScoreBar({ label, hint, value }: { label: string; hint?: string; value: number | null }) {
  return (
    <div className="grid grid-cols-[7.5rem_1fr_2.5rem] items-center gap-3 text-sm">
      <div>
        <div className="font-medium text-slate-700 dark:text-slate-300">{label}</div>
        {hint && <div className="text-xs text-slate-500 dark:text-slate-400">{hint}</div>}
      </div>
      <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800" role="img" aria-label={`${label} ${value ?? 'not scored'} of 5`}>
        {value !== null && (
          <div className="h-2 rounded-full" style={{ width: `${(value / 5) * 100}%`, background: 'var(--chart-series)' }} />
        )}
      </div>
      <span className="text-right font-semibold tabular-nums">{value ?? '–'}</span>
    </div>
  )
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800/50">
      <div className="text-xs font-medium text-slate-500 dark:text-slate-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums tracking-tight">{value}</div>
      {hint && <div className="text-xs text-slate-500 dark:text-slate-400">{hint}</div>}
    </div>
  )
}

// Placeholders like [number of users] are things the candidate should fill in.
function WithPlaceholders({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\[[^\]]+\])/).map((part, i) =>
        part.startsWith('[')
          ? <mark key={i} className="rounded bg-amber-100 px-1 text-amber-900 dark:bg-amber-900/70 dark:text-amber-100">{part}</mark>
          : <span key={i}>{part}</span>,
      )}
    </>
  )
}

interface PracticeProps {
  history: PracticeOut[]
  onAttempt: (a: PracticeOut) => void
}

export function ReportView({ report, practice }: { report: ReportOut; practice?: PracticeProps }) {
  const s = report.scores
  const m = report.metrics
  if (!s || !m) return null
  // A dimension that applies to none of the topics (e.g. impact in a CS fundamentals round) is hidden.
  const shown = DIMENSIONS.filter((d) => s.topics.some((t) => t.scores[d]?.applicable !== false))
  const r = rating(s.overall_score)
  const scored = shown.filter((d) => s.overall[d] !== null)
  const best = scored.length ? scored.reduce((a, b) => ((s.overall[a] ?? 0) >= (s.overall[b] ?? 0) ? a : b)) : null
  const worst = scored.length ? scored.reduce((a, b) => ((s.overall[a] ?? 5) <= (s.overall[b] ?? 5) ? a : b)) : null

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-col gap-8 md:flex-row md:items-center">
          <div className="flex items-center gap-6 md:w-80 md:flex-col md:items-start md:gap-4">
            <ScoreRing value={s.overall_score} />
            <div>
              <Badge tone={r.tone}>{r.label}</Badge>
              {best && worst && best !== worst && (
                <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">
                  Strongest at <span className="font-medium text-slate-900 dark:text-white">{LABEL[best].toLowerCase()}</span>.
                  Biggest opportunity: <span className="font-medium text-slate-900 dark:text-white">{LABEL[worst].toLowerCase()}</span>.
                </p>
              )}
            </div>
          </div>
          <div className="flex-1 space-y-4">
            {shown.map((d) => <ScoreBar key={d} label={LABEL[d]} hint={DIM_HINT[d]} value={s.overall[d]} />)}
          </div>
        </div>
      </Card>

      <Card>
        <SectionTitle title="Delivery" description="How you said it, not just what you said." />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Tile label="Filler words" value={`${m.filler_rate}`} hint="per 100 words" />
          <Tile label="Average answer" value={`${m.avg_answer_words}`} hint="words" />
          <Tile label="You talked" value={`${Math.round(m.talk_ratio * 100)}%`} hint="of all words" />
          <Tile label="Pace" value={m.avg_wpm ? `${m.avg_wpm}` : '–'} hint={m.avg_wpm ? 'words per minute' : 'voice interviews only'} />
        </div>
        {(m.top_fillers.length > 0 || m.answers.some((a) => a.rambling)) && (
          <div className="mt-4 space-y-1 text-sm text-slate-600 dark:text-slate-400">
            {m.top_fillers.length > 0 && <p>Most used fillers: {m.top_fillers.map(([w, n]) => `“${w}” ×${n}`).join(', ')}</p>}
            {m.answers.some((a) => a.rambling) && (
              <p>Your longest answer ran {m.longest_answer_words} words. Aim for under about 250 when speaking.</p>
            )}
          </div>
        )}
      </Card>

      <section className="space-y-4">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">By topic</h2>
        {s.topics.map((t) => (
          <Card key={t.topic_index}>
            <SectionTitle title={t.title} action={<Badge tone="neutral">{t.kind === 'fundamentals' ? 'Concept' : t.kind[0].toUpperCase() + t.kind.slice(1)}</Badge>} />
            <div className="divide-y divide-slate-100 dark:divide-slate-800">
              {DIMENSIONS.map((d) => {
                const sc = t.scores[d]
                if (!sc || sc.applicable === false) return null
                return (
                  <div key={d} className="space-y-2 py-4 first:pt-0 last:pb-0">
                    <ScoreBar label={LABEL[d]} value={sc.score} />
                    <p className="text-sm text-slate-600 sm:pl-[8.25rem] dark:text-slate-400">{sc.justification}</p>
                    {sc.evidence.map((q, i) => (
                      <blockquote key={i} className="flex gap-2 text-sm text-slate-700 sm:pl-[8.25rem] dark:text-slate-300">
                        <IconQuote size={14} className="mt-1 shrink-0 text-slate-300 dark:text-slate-600" />
                        <span className="italic">{q}</span>
                      </blockquote>
                    ))}
                  </div>
                )
              })}
            </div>
          </Card>
        ))}
      </section>

      {report.say_it_better && report.say_it_better.length > 0 && (
        <section className="space-y-4">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              <IconSparkles size={16} /> Say it better
            </h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Stronger versions of your weakest answers. Answers about your work use only what you said and what's on your
              profile: fill in the <mark className="rounded bg-amber-100 px-1 dark:bg-amber-900/70 dark:text-amber-100">highlighted</mark> parts
              with your real numbers. Then practise and see what improved.
            </p>
          </div>
          {report.say_it_better.map((item) => (
            <Card key={item.turn_idx} className="scroll-mt-24 space-y-4 text-sm">
              <span id={`answer-${item.turn_idx}`} className="block" />
              <p className="font-medium text-slate-900 dark:text-white">{item.question}</p>
              <div className="grid gap-4 md:grid-cols-2">
                <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                  <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">You said</p>
                  <p className="leading-relaxed text-slate-700 dark:text-slate-300">{item.original}</p>
                  {item.missing.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {item.missing.map((x) => <Badge key={x} tone="amber">Missing: {x}</Badge>)}
                    </div>
                  )}
                </div>
                <div className="rounded-xl bg-indigo-50/70 p-4 dark:bg-indigo-950/50">
                  <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">Stronger answer</p>
                  {item.improved_answer ? (
                    <p className="leading-relaxed text-slate-800 dark:text-slate-100"><WithPlaceholders text={item.improved_answer} /></p>
                  ) : (
                    <p className="text-slate-500 dark:text-slate-400">
                      We didn't show a rewrite here: the draft included details you never mentioned, so it was withheld.
                    </p>
                  )}
                </div>
              </div>
              {practice && (
                <div className="border-t border-slate-100 pt-4 dark:border-slate-800">
                  <PracticeBox reportId={report.id} turnIdx={item.turn_idx}
                    history={practice.history.filter((a) => a.turn_idx === item.turn_idx)} onAttempt={practice.onAttempt} />
                </div>
              )}
            </Card>
          ))}
        </section>
      )}

      {report.model_answers && report.model_answers.length > 0 && <ModelAnswers items={report.model_answers} />}
    </div>
  )
}

// A revision sheet for concept questions: what a strong answer covers, ticked against what you
// said, and the model answer (folded, so you can try to recall it first).
function ModelAnswers({ items }: { items: ModelAnswer[] }) {
  return (
    <section className="space-y-4">
      <div>
        <h2 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
          <IconBook size={16} /> Model answers
        </h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Every concept question from this interview, including ones you skipped. The key points are what a strong answer
          covers; the ticked ones you covered. Try answering out loud before you open the model answer.
        </p>
      </div>
      {items.map((m) => {
        const got = m.key_points.filter((k) => k.covered).length
        return (
          <Card key={m.topic_index} className="space-y-4 text-sm">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p className="text-xs font-medium text-slate-500 dark:text-slate-400">{m.title}</p>
                <p className="mt-0.5 font-medium text-slate-900 dark:text-white">{m.question}</p>
              </div>
              <Badge tone={got === m.key_points.length ? 'green' : got === 0 ? 'amber' : 'blue'}>
                {got} of {m.key_points.length} key points
              </Badge>
            </div>
            <ul className="grid gap-1.5 sm:grid-cols-2">
              {m.key_points.map((k) => (
                <li key={k.point} className="flex items-start gap-2">
                  {k.covered
                    ? <IconCheck size={16} className="mt-0.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-label="Covered" />
                    : <span className="mt-[5px] h-2.5 w-2.5 shrink-0 rounded-full border-2 border-slate-300 dark:border-slate-600" aria-label="Not covered" />}
                  <span className={k.covered ? 'text-slate-800 dark:text-slate-200' : 'text-slate-600 dark:text-slate-400'}>{k.point}</span>
                </li>
              ))}
            </ul>
            {m.model_answer ? (
              <details className="group rounded-xl bg-emerald-50/70 p-4 dark:bg-emerald-950/40">
                <summary className="cursor-pointer select-none font-medium text-emerald-800 dark:text-emerald-300">
                  Show model answer
                </summary>
                <p className="mt-2 leading-relaxed text-slate-800 dark:text-slate-100">{m.model_answer}</p>
              </details>
            ) : (
              <p className="text-slate-500 dark:text-slate-400">The model answer couldn't be written this time; the key points above are what to cover.</p>
            )}
          </Card>
        )
      })}
    </section>
  )
}

function Generating() {
  const steps = ['Scoring each topic against the rubric', 'Checking every quote against your answers', 'Measuring delivery', 'Writing stronger versions of your weakest answers', 'Writing model answers for concept questions']
  return (
    <Card className="mx-auto max-w-lg space-y-6 p-8 text-center">
      <Spinner size={32} className="mx-auto text-indigo-600 dark:text-indigo-400" />
      <div>
        <h2 className="text-lg font-semibold">Preparing your feedback</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">This usually takes under a minute. You can leave this page; we'll keep working.</p>
      </div>
      <ul className="space-y-2 text-left text-sm text-slate-600 dark:text-slate-400">
        {steps.map((s) => <li key={s} className="flex items-center gap-2"><IconCheck size={14} className="text-slate-300 dark:text-slate-600" />{s}</li>)}
      </ul>
    </Card>
  )
}

export default function Report() {
  useTitle('Feedback report')
  const { id = '' } = useParams()
  const toast = useToast()
  const [report, setReport] = useState<ReportOut | null>(null)
  const [session, setSession] = useState<SessionDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shareUrl, setShareUrl] = useState<string | null>(null)
  const [shareOpen, setShareOpen] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [practice, setPractice] = useState<PracticeOut[]>([])
  const [reloadKey, setReloadKey] = useState(0) // bumped after "Try again" to restart polling

  useEffect(() => {
    api<SessionDetail>('GET', `/sessions/${id}`).then(setSession).catch(() => {})
  }, [id])

  // Opened from a plan's practice task (#answer-N): scroll to that answer once it renders.
  const ready = report?.status === 'done'
  useEffect(() => {
    if (!ready || !location.hash.startsWith('#answer-')) return
    window.setTimeout(() => document.getElementById(location.hash.slice(1))?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 300)
  }, [ready])

  useEffect(() => {
    let timer: number | undefined
    let cancelled = false
    const load = async () => {
      try {
        const r = await api<ReportOut>('GET', `/sessions/${id}/report`)
        if (cancelled) return
        setReport(r)
        if (r.status === 'pending' || r.status === 'processing') timer = window.setTimeout(load, 2000)
        if (r.status === 'done') {
          const attempts = await api<PracticeOut[]>('GET', `/reports/${r.id}/practice`)
          if (!cancelled) setPractice(attempts)
        }
      } catch (e) {
        if (!cancelled) setError((e as Error).message)
      }
    }
    load()
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [id, reloadKey])

  async function createShare() {
    if (!report) return
    setSharing(true)
    try {
      const { token } = await api<{ token: string }>('POST', `/reports/${report.id}/share`)
      setShareUrl(`${location.origin}/shared/${token}`)
      setReport({ ...report, shared: true })
    } catch (e) {
      toast('error', (e as Error).message)
    } finally {
      setSharing(false)
    }
  }

  async function stopSharing() {
    if (!report) return
    try {
      await api('DELETE', `/reports/${report.id}/share`)
      setShareUrl(null)
      setReport({ ...report, shared: false })
      setShareOpen(false)
      toast('success', 'Sharing turned off. The old link no longer works.')
    } catch (e) {
      toast('error', (e as Error).message)
    }
  }

  async function copyLink() {
    if (!shareUrl) return
    try {
      await navigator.clipboard.writeText(shareUrl)
      toast('success', 'Link copied to clipboard.')
    } catch {
      toast('info', 'Select the link and copy it manually.')
    }
  }

  async function retry() {
    if (!report) return
    try {
      setReport(await api<ReportOut>('POST', `/reports/${report.id}/retry`))
      setReloadKey((k) => k + 1)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const meta = session
    ? `${INTERVIEW_TYPES[session.interview_type]} · ${new Date(session.created_at).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })} · ${session.duration_s / 60} min`
    : undefined
  const back = (
    <Link to="/interviews" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white">
      <IconArrowLeft size={16} />Interviews
    </Link>
  )

  if (error) {
    return (
      <>
        <PageHeader title="Feedback report" back={back} />
        <Alert tone="error" title="We couldn't load this report">{error}</Alert>
      </>
    )
  }
  if (!report || report.status === 'pending' || report.status === 'processing') {
    return <><PageHeader title="Feedback report" description={meta} back={back} /><Generating /></>
  }
  if (report.status === 'failed') {
    return (
      <>
        <PageHeader title="Feedback report" description={meta} back={back} />
        <Alert tone="error" title="We couldn't generate this report"
          action={<Button size="sm" onClick={retry}><IconRefresh size={14} />Try again</Button>}>
          {report.error ?? 'The AI service may be busy.'} Your interview is saved, so nothing is lost.
        </Alert>
      </>
    )
  }

  return (
    <>
      <PageHeader title="Feedback report" description={meta} back={back}
        actions={<>
          <Button variant="secondary" onClick={() => setShareOpen(true)}>
            <IconShare size={16} />{report.shared ? 'Shared' : 'Share'}
          </Button>
          <Link to="/interviews/new"><Button>Practise again <IconArrowRight size={16} /></Button></Link>
        </>} />
      <div className="space-y-6">
        <ReportView report={report}
          practice={{ history: practice, onAttempt: (a) => setPractice((prev) => [...prev, a]) }} />
        <RateFeedback report={report} onRated={setReport} />
      </div>

      <Dialog open={shareOpen} onClose={() => setShareOpen(false)} title="Share this report"
        footer={report.shared
          ? <><Button variant="danger" onClick={stopSharing}>Stop sharing</Button><Button onClick={() => setShareOpen(false)}>Done</Button></>
          : <><Button variant="secondary" onClick={() => setShareOpen(false)}>Cancel</Button><Button loading={sharing} onClick={createShare}>Create link</Button></>}>
        <div className="space-y-4">
          <p>Anyone with the link can view the scores and feedback (read-only). Your email and practice answers aren't included. You can turn the link off at any time.</p>
          {shareUrl && (
            <div className="flex gap-2">
              <input readOnly value={shareUrl} onFocus={(e) => e.target.select()} aria-label="Share link"
                className="h-10 min-w-0 flex-1 rounded-lg bg-slate-50 px-3 text-sm ring-1 ring-inset ring-slate-300 dark:bg-slate-950 dark:ring-slate-700" />
              <Button variant="secondary" onClick={copyLink}><IconCopy size={16} />Copy</Button>
            </div>
          )}
          {report.shared && !shareUrl && (
            <p className="text-slate-500 dark:text-slate-400">This report already has an active link. Stop sharing to revoke it, then create a new one if needed.</p>
          )}
        </div>
      </Dialog>
    </>
  )
}

function RateFeedback({ report, onRated }: { report: ReportOut; onRated: (r: ReportOut) => void }) {
  const toast = useToast()
  const [askWhy, setAskWhy] = useState(false)
  const [comment, setComment] = useState('')
  async function rate(useful: boolean, why?: string) {
    try {
      onRated(await api<ReportOut>('POST', `/reports/${report.id}/rating`, { useful, comment: why || null }))
      setAskWhy(false)
      toast('success', 'Thanks for the feedback. It helps us improve.')
    } catch (e) {
      toast('error', (e as Error).message)
    }
  }
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm font-medium">Was this feedback useful?</span>
        <Button size="sm" variant={report.useful === true ? 'primary' : 'secondary'} onClick={() => rate(true)}>Yes</Button>
        <Button size="sm" variant={report.useful === false ? 'primary' : 'secondary'} onClick={() => setAskWhy(true)}>No</Button>
        {report.useful !== null && !askWhy && <span className="text-sm text-slate-500 dark:text-slate-400">Thanks for telling us.</span>}
      </div>
      {askWhy && (
        <div className="mt-4 space-y-2">
          <TextArea rows={2} maxLength={500} placeholder="What was missing or wrong? (optional)" value={comment}
            onChange={(e) => setComment(e.target.value)} aria-label="What was missing or wrong" />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setAskWhy(false)}>Cancel</Button>
            <Button size="sm" onClick={() => rate(false, comment)}>Send feedback</Button>
          </div>
        </div>
      )}
    </Card>
  )
}

export function SharedReport() {
  useTitle('Shared interview report')
  const { token = '' } = useParams()
  const [report, setReport] = useState<ReportOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api<ReportOut>('GET', `/shared/${token}`).then(setReport).catch((e) => setError(e.message))
  }, [token])
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-950">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between px-4 sm:px-6">
          <Link to="/"><Logo /></Link>
          <Link to="/signup"><Button size="sm">Try Probe free</Button></Link>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <PageHeader title="Interview feedback report" description="Shared read-only report from a Probe mock interview." />
        {error && <Alert tone="error" title="This link isn't available">The owner may have stopped sharing it, or the link is incomplete.</Alert>}
        {!report && !error && <div className="flex justify-center py-16"><Spinner size={24} className="text-indigo-600" /></div>}
        {report && <ReportView report={report} />}
      </main>
    </div>
  )
}
