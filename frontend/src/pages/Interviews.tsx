import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  IconArrowRight, IconBook, IconChart, IconCheck, IconCode, IconFile, IconLayers, IconMessage, IconPlus, IconUsers,
} from '../icons'
import { api, ApiError } from '../lib/api'
import { useAuth } from '../lib/auth'
import { INTERVIEW_TYPES, SUBJECTS, type HistoryOut, type Page, type SessionOut } from '../lib/types'
import { NextUpCard } from './Plan'
import { Badge, Button, Card, EmptyState, ErrorText, PageHeader, Skeleton, Spinner, StatCard, useTitle, useToast } from '../ui'

export const TYPE_ICON: Record<string, typeof IconCode> = {
  project_deep_dive: IconCode,
  behavioural: IconUsers,
  cs_fundamentals: IconBook,
  mixed: IconLayers,
}

const STATUS: Record<string, { label: string; tone: 'neutral' | 'indigo' | 'green' | 'amber' | 'red' }> = {
  planning: { label: 'Preparing', tone: 'neutral' },
  ready: { label: 'Not started', tone: 'neutral' },
  active: { label: 'In progress', tone: 'indigo' },
  ended: { label: 'Completed', tone: 'green' },
  failed: { label: 'Failed', tone: 'red' },
}

const isGenerating = (s: SessionOut) =>
  s.status === 'ended' && (s.report_status === 'pending' || s.report_status === 'processing')

function when(iso: string) {
  const d = new Date(iso)
  const days = Math.floor((Date.now() - d.getTime()) / 86_400_000)
  if (days === 0) return `Today, ${d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`
  if (days === 1) return 'Yesterday'
  if (days < 7) return `${days} days ago`
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

function Onboarding({ hasProfile }: { hasProfile: boolean }) {
  const steps = [
    { done: true, title: 'Create your account' },
    { done: hasProfile, title: 'Upload your resume and review your profile', to: '/profile' },
    { done: false, title: 'Take your first interview', to: '/interviews/new' },
  ]
  const next = steps.find((s) => !s.done)
  return (
    <Card className="overflow-hidden p-0">
      <div className="grid gap-6 p-6 md:grid-cols-[1fr_auto] md:items-center">
        <div>
          <h2 className="font-semibold">Get set up in two minutes</h2>
          <ol className="mt-4 space-y-3">
            {steps.map((s, i) => (
              <li key={s.title} className="flex items-center gap-3 text-sm">
                <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${s.done
                  ? 'bg-emerald-500 text-white' : 'bg-slate-100 text-slate-600 ring-1 ring-slate-300 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700'}`}>
                  {s.done ? <IconCheck size={14} /> : i + 1}
                </span>
                <span className={s.done ? 'text-slate-400 line-through dark:text-slate-500' : ''}>{s.title}</span>
              </li>
            ))}
          </ol>
        </div>
        {next?.to && (
          <Link to={next.to}>
            <Button size="lg">{hasProfile ? 'Start an interview' : 'Upload your resume'} <IconArrowRight size={18} /></Button>
          </Link>
        )}
      </div>
    </Card>
  )
}

function ReportAction({ s, onRetry }: { s: SessionOut; onRetry: (reportId: string) => void }) {
  if (s.status === 'ready' || s.status === 'active')
    return <Link to={`/interviews/${s.id}`}><Button size="sm" variant="secondary">{s.status === 'active' ? 'Resume' : 'Start'}</Button></Link>
  if (s.status !== 'ended') return null
  if (isGenerating(s))
    return (
      <span className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400">
        <Spinner className="text-indigo-600 dark:text-indigo-400" /> Generating report…
      </span>
    )
  if (s.report_status === 'failed' && s.report_id)
    return (
      <span className="flex items-center gap-3">
        <Badge tone="red">Report failed</Badge>
        <Button size="sm" variant="secondary" onClick={() => onRetry(s.report_id!)}>Try again</Button>
      </span>
    )
  return <Link to={`/interviews/${s.id}/report`}><Button size="sm" variant="secondary">View report</Button></Link>
}

export default function Interviews() {
  useTitle('Interviews')
  const { user } = useAuth()
  const toast = useToast()
  const [page, setPage] = useState<Page<SessionOut> | null>(null)
  const [history, setHistory] = useState<HistoryOut | null>(null)
  const [hasProfile, setHasProfile] = useState<boolean | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(
    () => api<Page<SessionOut>>('GET', '/sessions?limit=50').then(setPage).catch((e) => setError(e.message)),
    [],
  )

  useEffect(() => {
    load()
    api<HistoryOut>('GET', '/history').then(setHistory).catch(() => setHistory(null))
    api('GET', '/profile').then(() => setHasProfile(true))
      .catch((e) => setHasProfile(!(e instanceof ApiError && e.status === 404)))
  }, [load])

  // Reports are generated automatically when an interview ends; refresh until they're ready.
  const generating = page?.items.some(isGenerating) ?? false
  useEffect(() => {
    if (!generating) return
    const timer = window.setInterval(() => {
      load()
      api<HistoryOut>('GET', '/history').then(setHistory).catch(() => {})
    }, 3000)
    return () => window.clearInterval(timer)
  }, [generating, load])

  async function retry(reportId: string) {
    try {
      await api('POST', `/reports/${reportId}/retry`)
      toast('info', 'Generating your report again.')
      await load()
    } catch (e) {
      toast('error', (e as Error).message)
    }
  }

  const completed = history?.points.length ?? 0
  const scores = history?.points.map((p) => p.overall_score).filter((v): v is number => v !== null) ?? []
  const avg = scores.length ? (scores.reduce((a, b) => a + b, 0) / scores.length).toFixed(1) : '–'
  const latest = scores.length ? scores[scores.length - 1].toFixed(1) : '–'
  const first = user?.email.split('@')[0]
  const showOnboarding = hasProfile === false || (page !== null && page.items.length === 0)

  return (
    <>
      <PageHeader
        title={completed ? `Welcome back${first ? `, ${first}` : ''}` : 'Your interviews'}
        description="Practise, review your feedback, and track how you improve."
        actions={<Link to="/interviews/new" className="sm:hidden"><Button><IconPlus size={16} />New interview</Button></Link>}
      />

      <div className="space-y-8">
        <ErrorText error={error} />
        {showOnboarding && hasProfile !== null && <Onboarding hasProfile={hasProfile} />}
        {hasProfile && <NextUpCard />}

        {completed > 0 && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Interviews completed" value={completed} icon={<IconMessage size={16} />} />
            <StatCard label="Latest score" value={<>{latest}<span className="text-base font-normal text-slate-400"> / 5</span></>} icon={<IconChart size={16} />} />
            <StatCard label="Average score" value={<>{avg}<span className="text-base font-normal text-slate-400"> / 5</span></>} icon={<IconChart size={16} />} />
            <StatCard label="Focus area" value={<span className="text-lg capitalize">{history?.weakest?.dimension ?? '–'}</span>}
              hint={history?.weakest ? `avg ${history.weakest.average} / 5` : 'after a few interviews'} />
          </div>
        )}

        <section>
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">History</h2>
          {page === null && !error ? (
            <Card className="space-y-5">
              {[0, 1, 2].map((i) => (
                <div key={i} className="flex items-center gap-4">
                  <Skeleton className="h-10 w-10 rounded-xl" />
                  <div className="flex-1 space-y-2"><Skeleton className="h-4 w-48" /><Skeleton className="h-3 w-72" /></div>
                  <Skeleton className="h-8 w-24" />
                </div>
              ))}
            </Card>
          ) : page?.items.length === 0 ? (
            <EmptyState icon={<IconMessage />} title="No interviews yet"
              action={<Link to={hasProfile ? '/interviews/new' : '/profile'}><Button>{hasProfile ? 'Start your first interview' : 'Upload your resume'}</Button></Link>}>
              Your interviews and feedback reports will appear here.
            </EmptyState>
          ) : (
            <Card className="divide-y divide-slate-100 p-0 dark:divide-slate-800">
              {page?.items.map((s) => {
                const Icon = TYPE_ICON[s.interview_type] ?? IconMessage
                const st = STATUS[s.status] ?? { label: s.status, tone: 'neutral' as const }
                return (
                  <div key={s.id} className="flex flex-wrap items-center gap-4 px-5 py-4 sm:flex-nowrap">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                      <Icon size={18} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{INTERVIEW_TYPES[s.interview_type]}</span>
                        <Badge tone={st.tone} dot={s.status === 'active'}>{st.label}</Badge>
                      </div>
                      <p className="mt-0.5 truncate text-sm text-slate-500 dark:text-slate-400">
                        {when(s.created_at)} · {s.duration_s / 60} min · <span className="capitalize">{s.difficulty}</span>
                        {s.subjects && s.subjects.length > 0 && ` · ${s.subjects.map((k) => SUBJECTS[k] ?? k).join(', ')}`}
                      </p>
                    </div>
                    <ReportAction s={s} onRetry={retry} />
                  </div>
                )
              })}
            </Card>
          )}
        </section>

        {hasProfile && completed === 0 && page && page.items.length > 0 && (
          <p className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400">
            <IconFile size={16} /> Finish an interview to see your scores and progress here.
          </p>
        )}
      </div>
    </>
  )
}
