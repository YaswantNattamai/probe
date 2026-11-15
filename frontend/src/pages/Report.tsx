import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { DIMENSIONS, type Dimension, type PracticeOut, type ReportOut } from '../lib/types'
import { Button, Card, ErrorText } from '../ui'
import { PracticeBox } from './Practice'

const LABEL: Record<Dimension, string> = {
  clarity: 'Clarity', depth: 'Depth', ownership: 'Ownership', impact: 'Impact', structure: 'Structure',
}

// One magnitude, one hue (sequential blue); value printed beside each bar in text ink.
function ScoreBar({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="flex items-center gap-3 text-sm">
      <span className="w-24 text-slate-600 dark:text-slate-400">{label}</span>
      <div className="h-2 flex-1 rounded bg-slate-100 dark:bg-slate-800" role="img" aria-label={`${label} ${value ?? 'not scored'} of 5`}>
        {value !== null && (
          <div className="h-2 rounded-r bg-[#2a78d6] dark:bg-[#3987e5]" style={{ width: `${(value / 5) * 100}%` }} />
        )}
      </div>
      <span className="w-10 text-right font-medium tabular-nums">{value ?? '–'}</span>
    </div>
  )
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
      <div className="text-xs text-slate-500 dark:text-slate-400">{label}</div>
      <div className="text-xl font-semibold tabular-nums">{value}</div>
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
          ? <mark key={i} className="rounded bg-amber-100 dark:bg-amber-900 px-1 text-amber-900 dark:text-amber-100">{part}</mark>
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
  return (
    <div className="space-y-6">
      <Card className="space-y-3">
        <div className="flex items-baseline justify-between">
          <h2 className="font-semibold">Overall</h2>
          <span className="text-3xl font-semibold tabular-nums">
            {s.overall_score ?? '–'}<span className="text-base text-slate-500 dark:text-slate-400"> / 5</span>
          </span>
        </div>
        {shown.map((d) => <ScoreBar key={d} label={LABEL[d]} value={s.overall[d]} />)}
      </Card>

      <Card>
        <h2 className="mb-3 font-semibold">Delivery</h2>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Tile label="Filler words" value={`${m.filler_rate}`} hint="per 100 words" />
          <Tile label="Avg answer" value={`${m.avg_answer_words}`} hint="words" />
          <Tile label="You talked" value={`${Math.round(m.talk_ratio * 100)}%`} hint="of all words" />
          <Tile label="Pace" value={m.avg_wpm ? `${m.avg_wpm}` : '–'} hint={m.avg_wpm ? 'words/min' : 'voice mode only'} />
        </div>
        {m.top_fillers.length > 0 && (
          <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">
            Most used: {m.top_fillers.map(([w, n]) => `"${w}" ×${n}`).join(', ')}
          </p>
        )}
        {m.answers.some((a) => a.rambling) && (
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Your longest answer ran {m.longest_answer_words} words. Aim for under ~250 when speaking.
          </p>
        )}
      </Card>

      {s.topics.map((t) => (
        <Card key={t.topic_index} className="space-y-4">
          <h2 className="font-semibold">{t.title}</h2>
          {DIMENSIONS.map((d) => {
            const sc = t.scores[d]
            if (sc.applicable === false) return null
            return (
              <div key={d} className="space-y-1">
                <ScoreBar label={LABEL[d]} value={sc.score} />
                <p className="ml-27 text-sm text-slate-600 dark:text-slate-400">{sc.justification}</p>
                {sc.evidence.map((q, i) => (
                  <blockquote key={i} className="ml-27 border-l-2 border-slate-300 dark:border-slate-700 pl-3 text-sm italic text-slate-700 dark:text-slate-300">
                    “{q}”
                  </blockquote>
                ))}
              </div>
            )
          })}
        </Card>
      ))}

      {report.say_it_better && report.say_it_better.length > 0 && (
        <Card className="space-y-5">
          <div>
            <h2 className="font-semibold">Say it better</h2>
            <p className="text-sm text-slate-600 dark:text-slate-400">
              Stronger versions of your weakest answers. Answers about your work use only what you said
              and what's on your profile: fill in the <mark className="rounded bg-amber-100 dark:bg-amber-900 px-1">highlighted</mark> parts
              with your real numbers. Then practise: answer again and see what improved.
            </p>
          </div>
          {report.say_it_better.map((item) => (
            <div key={item.turn_idx} className="space-y-2 border-t border-slate-100 dark:border-slate-800 pt-4 text-sm">
              <p className="text-slate-500 dark:text-slate-400">Q: {item.question}</p>
              <p><span className="font-medium">You said:</span> {item.original}</p>
              <p><span className="font-medium">Missing:</span> {item.missing.join(', ')}</p>
              {item.improved_answer ? (
                <p className="rounded-lg bg-indigo-50 dark:bg-indigo-950 p-3">
                  <span className="font-medium">Stronger: </span><WithPlaceholders text={item.improved_answer} />
                </p>
              ) : (
                <p className="text-slate-500 dark:text-slate-400">
                  No rewrite shown: the draft included details you never mentioned, so it was withheld.
                </p>
              )}
              {practice && (
                <PracticeBox
                  reportId={report.id}
                  turnIdx={item.turn_idx}
                  history={practice.history.filter((a) => a.turn_idx === item.turn_idx)}
                  onAttempt={practice.onAttempt}
                />
              )}
            </div>
          ))}
        </Card>
      )}
    </div>
  )
}

export default function Report() {
  const { id = '' } = useParams()
  const [report, setReport] = useState<ReportOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shareUrl, setShareUrl] = useState<string | null>(null)
  const [practice, setPractice] = useState<PracticeOut[]>([])
  const [reloadKey, setReloadKey] = useState(0) // bumped after "Try again" to restart polling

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

  async function toggleShare() {
    if (!report) return
    if (report.shared) {
      await api('DELETE', `/reports/${report.id}/share`)
      setShareUrl(null)
      setReport({ ...report, shared: false })
    } else {
      const { token } = await api<{ token: string }>('POST', `/reports/${report.id}/share`)
      setShareUrl(`${location.origin}/shared/${token}`)
      setReport({ ...report, shared: true })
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

  if (error) return <ErrorText error={error} />
  if (!report || report.status === 'pending' || report.status === 'processing')
    return <Card>Generating your feedback report… this usually takes under a minute.</Card>
  if (report.status === 'failed')
    return (
      <Card className="space-y-3">
        <ErrorText error={report.error} />
        <Button onClick={retry}>Try again</Button>
      </Card>
    )

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <Link to="/history" className="text-sm text-indigo-700 dark:text-indigo-300">← Progress</Link>
        <div className="flex items-center gap-3">
          {shareUrl && <input readOnly value={shareUrl} className="w-72 rounded border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-950"
            onFocus={(e) => e.target.select()} />}
          <Button variant="secondary" onClick={toggleShare}>
            {report.shared ? 'Stop sharing' : 'Create share link'}
          </Button>
        </div>
      </div>
      <ReportView
        report={report}
        practice={{ history: practice, onAttempt: (a) => setPractice((prev) => [...prev, a]) }}
      />
      <RateFeedback report={report} onRated={setReport} />
    </div>
  )
}

function RateFeedback({ report, onRated }: { report: ReportOut; onRated: (r: ReportOut) => void }) {
  const [askWhy, setAskWhy] = useState(false)
  const [comment, setComment] = useState('')
  async function rate(useful: boolean, why?: string) {
    onRated(await api<ReportOut>('POST', `/reports/${report.id}/rating`, { useful, comment: why || null }))
    setAskWhy(false)
  }
  return (
    <Card className="flex flex-wrap items-center gap-3">
      <span className="text-sm font-medium">Was this feedback useful?</span>
      <Button variant={report.useful === true ? 'primary' : 'secondary'} onClick={() => rate(true)}>Yes</Button>
      <Button variant={report.useful === false ? 'primary' : 'secondary'} onClick={() => setAskWhy(true)}>No</Button>
      {report.useful !== null && !askWhy && <span className="text-sm text-slate-500 dark:text-slate-400">Thanks for telling us.</span>}
      {askWhy && (
        <div className="flex w-full gap-2">
          <input className="flex-1 bg-white dark:bg-slate-950 rounded-lg border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm" maxLength={500}
            placeholder="What was missing or wrong? (optional)" value={comment}
            onChange={(e) => setComment(e.target.value)} />
          <Button onClick={() => rate(false, comment)}>Send</Button>
        </div>
      )}
    </Card>
  )
}

export function SharedReport() {
  const { token = '' } = useParams()
  const [report, setReport] = useState<ReportOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    api<ReportOut>('GET', `/shared/${token}`).then(setReport).catch((e) => setError(e.message))
  }, [token])
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-500 dark:text-slate-400">Shared Probe interview report (read-only)</p>
      <ErrorText error={error} />
      {report && <ReportView report={report} />}
    </div>
  )
}
