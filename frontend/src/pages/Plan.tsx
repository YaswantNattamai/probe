import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  IconArrowRight, IconBook, IconCalendar, IconCheck, IconChevron, IconCode, IconMessage, IconMic, IconRefresh, IconSend,
  IconSparkles, IconTarget, IconUsers, IconX,
} from '../icons'
import { api, ApiError } from '../lib/api'
import type { AgentRunOut, AgentStep, CoachMessageOut, PlanFocus, PlanTask, PrepPlanOut } from '../lib/types'
import {
  Alert, Badge, Button, Card, Dialog, Field, Input, PageHeader, Segmented, SectionTitle, Spinner, TextArea, useTitle, useToast,
} from '../ui'

const FOCUS: { value: PlanFocus; label: string; desc: string; icon: typeof IconCode }[] = [
  { value: 'projects', label: 'Projects', desc: 'Questions about your resume', icon: IconCode },
  { value: 'cs', label: 'CS fundamentals', desc: 'DBMS, OS, networks, OOP', icon: IconBook },
  { value: 'dsa', label: 'Coding (DSA)', desc: 'Problems in a practice room', icon: IconTarget },
  { value: 'behavioural', label: 'Behavioural', desc: 'Teamwork, ownership, STAR', icon: IconUsers },
]

const KIND: Record<PlanTask['kind'], { label: string; icon: typeof IconMic; action: string }> = {
  interview: { label: 'Mock interview', icon: IconMic, action: 'Start interview' },
  practice: { label: 'Re-answer', icon: IconRefresh, action: 'Practise' },
  room: { label: 'Coding room', icon: IconCode, action: 'Open room' },
  review: { label: 'Review', icon: IconBook, action: 'Open report' },
}

const iso = (d: Date) => d.toISOString().slice(0, 10)
const todayIso = () => iso(new Date(Date.now() - new Date().getTimezoneOffset() * 60_000))
const prettyDate = (s: string, opts: Intl.DateTimeFormatOptions = { weekday: 'short', day: 'numeric', month: 'short' }) =>
  new Date(`${s}T00:00:00`).toLocaleDateString(undefined, opts)

// --- goal setup --------------------------------------------------------------------------------

function GoalForm({ onCreated }: { onCreated: (p: PrepPlanOut) => void }) {
  const toast = useToast()
  const max = iso(new Date(Date.now() + 90 * 86_400_000))
  const [form, setForm] = useState({
    company: '', role: '', interview_date: iso(new Date(Date.now() + 7 * 86_400_000)), minutes_per_day: 45,
    focus: ['projects', 'cs'] as PlanFocus[],
  })
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      onCreated(await api<PrepPlanOut>('POST', '/plans', { ...form, company: form.company || null, role: form.role || null }))
    } catch (err) {
      toast('error', (err as Error).message)
      setBusy(false)
    }
  }
  const toggle = (f: PlanFocus) =>
    setForm((s) => ({ ...s, focus: s.focus.includes(f) ? s.focus.filter((x) => x !== f) : [...s.focus, f] }))

  return (
    <div className="grid gap-8 lg:grid-cols-[1fr_22rem]">
      <Card>
        <form onSubmit={submit} className="space-y-7">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Company" hint="Optional"><Input value={form.company} maxLength={80} placeholder="e.g. Amazon" onChange={(e) => setForm({ ...form, company: e.target.value })} /></Field>
            <Field label="Role" hint="Optional"><Input value={form.role} maxLength={80} placeholder="e.g. SDE intern" onChange={(e) => setForm({ ...form, role: e.target.value })} /></Field>
          </div>
          <Field label="Interview date">
            <Input type="date" required min={todayIso()} max={max} value={form.interview_date}
              onChange={(e) => setForm({ ...form, interview_date: e.target.value })} />
          </Field>
          <div className="space-y-2">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">What will the interview cover?</p>
            <div className="grid gap-3 sm:grid-cols-2">
              {FOCUS.map((f) => {
                const on = form.focus.includes(f.value)
                return (
                  <button key={f.value} type="button" aria-pressed={on} onClick={() => toggle(f.value)}
                    className={`flex items-start gap-3 rounded-xl border p-3.5 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${on
                      ? 'border-indigo-600 bg-indigo-50/60 ring-1 ring-indigo-600 dark:border-indigo-400 dark:bg-indigo-950/40 dark:ring-indigo-400'
                      : 'border-slate-200 hover:border-slate-300 dark:border-slate-800 dark:hover:border-slate-700'}`}>
                    <f.icon size={18} className="mt-0.5 shrink-0 text-indigo-600 dark:text-indigo-400" />
                    <span className="flex-1">
                      <span className="block text-sm font-medium">{f.label}</span>
                      <span className="block text-xs text-slate-500 dark:text-slate-400">{f.desc}</span>
                    </span>
                    {on && <IconCheck size={16} className="text-indigo-600 dark:text-indigo-400" />}
                  </button>
                )
              })}
            </div>
          </div>
          <div className="space-y-2">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Time you can give each day</p>
            <Segmented label="Minutes per day" value={form.minutes_per_day} onChange={(v) => setForm({ ...form, minutes_per_day: v })}
              options={[20, 30, 45, 60, 90].map((m) => ({ value: m, label: `${m} min` }))} />
          </div>
          <Button type="submit" size="lg" className="w-full" loading={busy} disabled={form.focus.length === 0}>
            <IconSparkles size={18} />Build my plan
          </Button>
        </form>
      </Card>
      <aside className="space-y-4">
        <Card className="space-y-4">
          <h2 className="font-semibold">How your coach works</h2>
          <ul className="space-y-3 text-sm text-slate-600 dark:text-slate-400">
            {[
              'Reads your profile, scores and the answers that missed key points.',
              'Plans each day around your weakest areas, within your daily time.',
              'Adapts the plan after every interview you finish.',
              'Suggests changes; nothing changes until you approve it.',
            ].map((t) => <li key={t} className="flex gap-2.5"><IconCheck size={16} className="mt-0.5 shrink-0 text-emerald-600" />{t}</li>)}
          </ul>
        </Card>
        <p className="px-1 text-xs text-slate-500 dark:text-slate-400">
          Tip: do one or two interviews first, so the coach has real scores to plan from.
        </p>
      </aside>
    </div>
  )
}

// --- the coach's work, step by step -------------------------------------------------------------

function StepList({ run, live }: { run: AgentRunOut; live: boolean }) {
  const steps = run.steps.filter((s) => s.kind === 'tool')
  return (
    <ol className="space-y-2.5">
      {steps.map((s: AgentStep) => (
        <li key={s.index} className="flex items-start gap-3 text-sm">
          <span className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full ${s.ok
            ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300' : 'bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300'}`}>
            {s.ok ? <IconCheck size={12} /> : <IconX size={12} />}
          </span>
          <span className="min-w-0 flex-1">
            <span className="font-medium">{s.label}</span>
            {s.note && <span className={`block truncate text-xs ${s.ok ? 'text-slate-500 dark:text-slate-400' : 'text-amber-700 dark:text-amber-400'}`}>
              {s.ok ? s.note : `Fixing: ${s.note}`}
            </span>}
          </span>
          <span className="font-mono text-xs text-slate-400">{s.tool}</span>
        </li>
      ))}
      {live && (
        <li className="flex items-center gap-3 text-sm text-slate-500 dark:text-slate-400">
          <Spinner size={18} className="text-indigo-600 dark:text-indigo-400" />Thinking…
        </li>
      )}
    </ol>
  )
}

const TRIGGER: Record<AgentRunOut['trigger'], string> = {
  create: 'Built your plan', report: 'Reviewed a finished interview', manual: 'You asked for an update', chat: 'Answered a message',
}

function DecisionLog({ planId, version }: { planId: string; version: number }) {
  const [runs, setRuns] = useState<AgentRunOut[] | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  useEffect(() => { api<AgentRunOut[]>('GET', `/plans/${planId}/runs`).then(setRuns).catch(() => setRuns([])) }, [planId, version])
  if (!runs?.length) return null
  return (
    <Card>
      <SectionTitle title="How your coach decided" description="Every run: what started it, each tool it used, and what it cost." />
      <div className="divide-y divide-slate-100 dark:divide-slate-800">
        {runs.map((r) => (
          <div key={r.id} className="py-3 first:pt-0 last:pb-0">
            <button className="flex w-full items-center gap-3 text-left text-sm" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id}>
              <IconChevron size={14} className={`text-slate-400 transition-transform ${open === r.id ? 'rotate-90' : ''}`} />
              <span className="flex-1 font-medium">{TRIGGER[r.trigger]}</span>
              <Badge tone={r.status === 'completed' ? 'green' : r.status === 'fallback' ? 'amber' : r.status === 'failed' ? 'red' : 'neutral'}>
                {r.status === 'fallback' ? 'Basic plan' : r.status}
              </Badge>
              <span className="hidden text-xs text-slate-400 sm:inline">
                {r.steps.filter((s) => s.kind === 'tool').length} steps · {(r.input_tokens + r.output_tokens).toLocaleString()} tokens
              </span>
            </button>
            {open === r.id && (
              <div className="mt-3 pl-7">
                {r.error && <p className="mb-2 text-xs text-amber-700 dark:text-amber-400">{r.error}</p>}
                <StepList run={r} live={false} />
              </div>
            )}
          </div>
        ))}
      </div>
    </Card>
  )
}

// --- chat ----------------------------------------------------------------------------------------

function CoachChat({ plan, onClose, onDone }: { plan: PrepPlanOut; onClose: () => void; onDone: () => void }) {
  const toast = useToast()
  const [messages, setMessages] = useState<CoachMessageOut[]>([])
  const [text, setText] = useState('')
  const [run, setRun] = useState<AgentRunOut | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  const load = useCallback(() => api<CoachMessageOut[]>('GET', `/plans/${plan.id}/messages`).then(setMessages), [plan.id])
  useEffect(() => { void load() }, [load])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, run])

  // Poll the coach's run until it finishes.
  useEffect(() => {
    if (!run || run.status === 'completed' || run.status === 'failed' || run.status === 'fallback') return
    const t = window.setTimeout(async () => {
      const runs = await api<AgentRunOut[]>('GET', `/plans/${plan.id}/runs`)
      const latest = runs.find((r) => r.id === run.id) ?? run
      setRun(latest)
      if (!['queued', 'running'].includes(latest.status)) {
        await load()
        onDone()
        setRun(null)
      }
    }, 1200)
    return () => window.clearTimeout(t)
  }, [run, plan.id, load, onDone])

  async function send(e?: FormEvent) {
    e?.preventDefault()
    const msg = text.trim()
    if (!msg || run) return
    setText('')
    setMessages((m) => [...m, { id: `local-${Date.now()}`, role: 'user', content: msg, created_at: new Date().toISOString() }])
    try {
      setRun(await api<AgentRunOut>('POST', `/plans/${plan.id}/messages`, { text: msg }))
    } catch (err) {
      toast('error', (err as Error).message)
      void load()
    }
  }

  const suggestions = ['What should I focus on today?', 'I only have 20 minutes today', 'Why is depth my weakest skill?']
  return (
    <aside className="fixed inset-0 z-40 flex flex-col bg-white shadow-2xl sm:inset-y-0 sm:left-auto sm:right-0 sm:w-[26rem] sm:border-l sm:border-slate-200 dark:bg-slate-950 dark:sm:border-slate-800"
      aria-label="Coach chat">
      <header className="flex h-16 items-center justify-between border-b border-slate-200 px-4 dark:border-slate-800">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-violet-600 text-white"><IconSparkles size={16} /></span>
          <div>
            <p className="text-sm font-semibold">Your coach</p>
            <p className="text-xs text-slate-500 dark:text-slate-400">Uses your scores and plan</p>
          </div>
        </div>
        <button onClick={onClose} aria-label="Close chat" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"><IconX size={18} /></button>
      </header>
      <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
        {messages.length === 0 && (
          <div className="space-y-3 pt-6 text-center">
            <p className="text-sm text-slate-500 dark:text-slate-400">Ask about your plan, your scores, or what to practise.</p>
            <div className="flex flex-col items-center gap-2">
              {suggestions.map((s) => (
                <button key={s} onClick={() => setText(s)} className="rounded-full px-3 py-1.5 text-sm text-indigo-700 ring-1 ring-indigo-200 hover:bg-indigo-50 dark:text-indigo-300 dark:ring-indigo-900 dark:hover:bg-indigo-950">{s}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`flex ${m.role === 'user' ? 'justify-end' : ''}`}>
            <p className={`max-w-[85%] whitespace-pre-wrap rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed ${m.role === 'user'
              ? 'rounded-br-sm bg-indigo-600 text-white' : 'rounded-bl-sm bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-100'}`}>{m.content}</p>
          </div>
        ))}
        {run && (
          <div className="rounded-2xl bg-slate-50 p-3.5 dark:bg-slate-900"><StepList run={run} live /></div>
        )}
        <div ref={bottom} />
      </div>
      <form onSubmit={send} className="border-t border-slate-200 p-3 dark:border-slate-800">
        <div className="relative">
          <TextArea rows={2} value={text} maxLength={800} placeholder="Message your coach…" aria-label="Message your coach" className="pr-12"
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send() } }} />
          <button type="submit" disabled={!text.trim() || !!run} aria-label="Send"
            className="absolute bottom-2.5 right-2.5 flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white disabled:opacity-40"><IconSend size={15} /></button>
        </div>
      </form>
    </aside>
  )
}

// --- plan view -----------------------------------------------------------------------------------

function TaskRow({ task, isToday, onStart, onStatus, busy }: {
  task: PlanTask; isToday: boolean; onStart: () => void; onStatus: (s: PlanTask['status']) => void; busy: boolean
}) {
  const k = KIND[task.kind]
  const done = task.status === 'done'
  const skipped = task.status === 'skipped'
  return (
    <div className={`flex flex-wrap items-center gap-4 rounded-xl px-4 py-3.5 sm:flex-nowrap ${done || skipped ? 'opacity-60' : ''}`}>
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${done
        ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300' : 'bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300'}`}>
        {done ? <IconCheck size={16} /> : <k.icon size={16} />}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className={`font-medium ${done ? 'line-through decoration-slate-400' : ''}`}>{task.title}</span>
          <span className="text-xs text-slate-400">{k.label} · {task.minutes} min</span>
          {task.status === 'in_progress' && <Badge tone="indigo" dot>In progress</Badge>}
          {skipped && <Badge>Skipped</Badge>}
        </div>
        <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">{task.why}</p>
      </div>
      <div className="flex items-center gap-1">
        {!done && !skipped && (
          <Button size="sm" variant={isToday ? 'primary' : 'secondary'} onClick={onStart} loading={busy}>
            {task.status === 'in_progress' ? 'Continue' : k.action}
          </Button>
        )}
        {done || skipped ? (
          <Button size="sm" variant="ghost" onClick={() => onStatus('todo')}>Undo</Button>
        ) : (
          <>
            <button onClick={() => onStatus('done')} title="Mark done" aria-label={`Mark ${task.title} done`}
              className="rounded-lg p-2 text-slate-400 hover:bg-slate-100 hover:text-emerald-600 dark:hover:bg-slate-800"><IconCheck size={16} /></button>
            <button onClick={() => onStatus('skipped')} title="Skip" aria-label={`Skip ${task.title}`}
              className="rounded-lg p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"><IconX size={16} /></button>
          </>
        )}
      </div>
    </div>
  )
}

function ProgressRing({ value }: { value: number }) {
  const r = 22, c = 2 * Math.PI * r
  return (
    <svg viewBox="0 0 52 52" className="h-14 w-14 -rotate-90" role="img" aria-label={`${Math.round(value * 100)}% of tasks done`}>
      <circle cx="26" cy="26" r={r} fill="none" strokeWidth="5" style={{ stroke: 'var(--chart-track)' }} />
      <circle cx="26" cy="26" r={r} fill="none" strokeWidth="5" strokeLinecap="round"
        style={{ stroke: 'var(--chart-series)', strokeDasharray: c, strokeDashoffset: c * (1 - value), transition: 'stroke-dashoffset 600ms' }} />
    </svg>
  )
}

export default function Plan() {
  useTitle('Prep plan')
  const navigate = useNavigate()
  const toast = useToast()
  const [plan, setPlan] = useState<PrepPlanOut | null | undefined>(undefined)
  const [chat, setChat] = useState(false)
  const [startingTask, setStartingTask] = useState<string | null>(null)
  const [newGoal, setNewGoal] = useState(false)
  const [showPast, setShowPast] = useState(false)

  const load = useCallback(async () => {
    try {
      setPlan(await api<PrepPlanOut>('GET', '/plans/current'))
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setPlan(null)
      else toast('error', (e as Error).message)
    }
  }, [toast])
  useEffect(() => { void load() }, [load])

  // While the coach works (building or re-planning), poll for its progress.
  const working = !!plan && (plan.status === 'building' || ['queued', 'running'].includes(plan.latest_run?.status ?? '') && plan.latest_run?.trigger !== 'chat')
  useEffect(() => {
    if (!working) return
    const t = window.setInterval(() => void load(), 1500)
    return () => window.clearInterval(t)
  }, [working, load])

  async function startTask(t: PlanTask) {
    if (!plan) return
    setStartingTask(t.id)
    try {
      const { url } = await api<{ url: string }>('POST', `/plans/${plan.id}/tasks/${t.id}/start`)
      navigate(url)
    } catch (e) {
      toast('error', (e as Error).message)
      setStartingTask(null)
    }
  }
  async function setStatus(t: PlanTask, status: PlanTask['status']) {
    if (!plan) return
    try { setPlan(await api<PrepPlanOut>('PATCH', `/plans/${plan.id}/tasks/${t.id}`, { status })) } catch (e) { toast('error', (e as Error).message) }
  }
  async function decide(accept: boolean) {
    if (!plan) return
    try {
      setPlan(await api<PrepPlanOut>('POST', `/plans/${plan.id}/proposal/${accept ? 'accept' : 'dismiss'}`))
      toast('success', accept ? 'Plan updated.' : 'Kept your current plan.')
    } catch (e) { toast('error', (e as Error).message) }
  }
  async function replan() {
    if (!plan) return
    try { await api('POST', `/plans/${plan.id}/replan`); await load() } catch (e) { toast('error', (e as Error).message) }
  }
  async function archive() {
    if (!plan) return
    await api('POST', `/plans/${plan.id}/archive`)
    setNewGoal(false)
    setPlan(null)
  }

  if (plan === undefined) return <div className="flex justify-center py-24"><Spinner size={24} className="text-indigo-600" /></div>

  if (plan === null) {
    return (
      <>
        <PageHeader title="Plan your prep" description="Tell your coach when your interview is. It builds a day-by-day plan from your own scores, and adapts it as you practise." />
        <GoalForm onCreated={(p) => setPlan(p)} />
      </>
    )
  }

  if (plan.status === 'building' || !plan.plan) {
    return (
      <div className="mx-auto max-w-xl py-6">
        <Card className="space-y-6 p-8">
          <div className="text-center">
            <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 to-violet-600 text-white shadow-lg shadow-indigo-500/20">
              <IconSparkles size={22} />
            </span>
            <h1 className="mt-4 text-xl font-semibold tracking-tight">Your coach is building your plan</h1>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Reading your scores and past answers. This takes a few seconds.</p>
          </div>
          {plan.latest_run && <StepList run={plan.latest_run} live />}
        </Card>
      </div>
    )
  }

  const doc = plan.plan
  const today = todayIso()
  const all = doc.days.flatMap((d) => d.tasks)
  const done = all.filter((t) => t.status === 'done').length
  const upcoming = doc.days.filter((d) => d.date >= today)
  const past = doc.days.filter((d) => d.date < today)
  const run = plan.latest_run
  const replanning = working && run?.trigger !== 'create'

  return (
    <>
      <PageHeader
        title={plan.title}
        description={<span className="flex items-center gap-1.5"><IconCalendar size={14} />Interview {prettyDate(plan.interview_date, { weekday: 'long', day: 'numeric', month: 'long' })} · {plan.days_left <= 0 ? 'today' : `${plan.days_left} ${plan.days_left === 1 ? 'day' : 'days'} left`}</span>}
        actions={<>
          <Button variant="secondary" onClick={replan} disabled={working}><IconRefresh size={16} />Update plan</Button>
          <Button onClick={() => setChat(true)}><IconMessage size={16} />Ask your coach</Button>
        </>}
      />

      <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
        <div className="space-y-6">
          {plan.proposal && (
            <Card className="border-indigo-200 bg-indigo-50/50 dark:border-indigo-900 dark:bg-indigo-950/30">
              <div className="flex items-start gap-3">
                <IconSparkles size={20} className="mt-0.5 shrink-0 text-indigo-600 dark:text-indigo-400" />
                <div className="flex-1">
                  <p className="font-semibold">Your coach suggests an update</p>
                  <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
                    {(plan.proposal.doc.changes.length ? plan.proposal.doc.changes : [plan.proposal.doc.summary]).map((c) => (
                      <li key={c} className="flex gap-2"><IconArrowRight size={14} className="mt-1 shrink-0 text-indigo-500" />{c}</li>
                    ))}
                  </ul>
                  <div className="mt-4 flex gap-2">
                    <Button size="sm" onClick={() => decide(true)}><IconCheck size={14} />Accept changes</Button>
                    <Button size="sm" variant="ghost" onClick={() => decide(false)}>Keep my plan</Button>
                  </div>
                </div>
              </div>
            </Card>
          )}

          {replanning && run && (
            <Card className="space-y-3">
              <p className="flex items-center gap-2 text-sm font-medium"><Spinner className="text-indigo-600" />
                {run.trigger === 'report' ? 'Your coach is looking at your latest interview…' : 'Your coach is reviewing your plan…'}</p>
              <StepList run={run} live />
            </Card>
          )}

          {doc.source === 'baseline' && (
            <Alert tone="info" title="This is a basic plan"
              action={<Button size="sm" variant="secondary" onClick={replan} disabled={working}>Ask the coach to refine it</Button>}>
              The AI coach wasn't available, so this plan was built from simple rules using your goal and scores.
            </Alert>
          )}

          <section className="space-y-4">
            {upcoming.map((day) => {
              const isToday = day.date === today
              return (
                <Card key={day.date} className={`p-0 ${isToday ? 'ring-2 ring-indigo-500/60 dark:ring-indigo-400/50' : ''}`}>
                  <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3 dark:border-slate-800">
                    <div className="flex items-center gap-2.5">
                      <span className="font-semibold">{isToday ? 'Today' : prettyDate(day.date)}</span>
                      {isToday && <span className="text-sm text-slate-500 dark:text-slate-400">{prettyDate(day.date)}</span>}
                    </div>
                    <span className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">{day.focus}</span>
                  </div>
                  <div className="divide-y divide-slate-100 p-1 dark:divide-slate-800">
                    {day.tasks.map((t) => (
                      <TaskRow key={t.id} task={t} isToday={isToday} busy={startingTask === t.id}
                        onStart={() => startTask(t)} onStatus={(s) => setStatus(t, s)} />
                    ))}
                  </div>
                </Card>
              )
            })}
            {upcoming.length === 0 && (
              <Alert tone="success" title="You've reached your interview day">Good luck! Start a new goal when you're ready for the next one.</Alert>
            )}
            {past.length > 0 && (
              <button onClick={() => setShowPast((v) => !v)} className="flex items-center gap-1.5 text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white">
                <IconChevron size={14} className={showPast ? 'rotate-90' : ''} />{showPast ? 'Hide' : 'Show'} past days ({past.length})
              </button>
            )}
            {showPast && past.map((day) => (
              <Card key={day.date} className="p-0 opacity-80">
                <div className="border-b border-slate-100 px-5 py-3 text-sm font-semibold dark:border-slate-800">{prettyDate(day.date)}</div>
                <div className="p-1">{day.tasks.map((t) => <TaskRow key={t.id} task={t} isToday={false} busy={false} onStart={() => startTask(t)} onStatus={(s) => setStatus(t, s)} />)}</div>
              </Card>
            ))}
          </section>

          <DecisionLog planId={plan.id} version={plan.version + (run?.status === 'completed' ? 1 : 0) + (plan.proposal ? 1 : 0)} />
        </div>

        <aside className="space-y-4 lg:sticky lg:top-24 lg:self-start">
          <Card className="space-y-4">
            <div className="flex items-center gap-4">
              <ProgressRing value={all.length ? done / all.length : 0} />
              <div>
                <p className="text-2xl font-semibold tabular-nums">{done}<span className="text-base font-normal text-slate-400"> / {all.length}</span></p>
                <p className="text-sm text-slate-500 dark:text-slate-400">tasks done</p>
              </div>
            </div>
            <div className="border-t border-slate-100 pt-4 dark:border-slate-800">
              <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400"><IconSparkles size={12} />Coach's strategy</p>
              <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{doc.summary}</p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {plan.focus.map((f) => <Badge key={f}>{FOCUS.find((x) => x.value === f)?.label ?? f}</Badge>)}
              <Badge>{plan.minutes_per_day} min/day</Badge>
            </div>
          </Card>
          <button onClick={() => setNewGoal(true)} className="w-full text-center text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white">
            Preparing for a different interview?
          </button>
        </aside>
      </div>

      {chat && <CoachChat plan={plan} onClose={() => setChat(false)} onDone={() => void load()} />}

      <Dialog open={newGoal} onClose={() => setNewGoal(false)} title="Start a new goal?"
        footer={<><Button variant="secondary" onClick={() => setNewGoal(false)}>Cancel</Button><Button onClick={archive}>Start fresh</Button></>}>
        This plan is archived and you set a new interview date. Your interviews, reports and scores stay.
      </Dialog>
    </>
  )
}

export function NextUpCard() {
  const navigate = useNavigate()
  const [plan, setPlan] = useState<PrepPlanOut | null | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  useEffect(() => { api<PrepPlanOut>('GET', '/plans/current').then(setPlan).catch(() => setPlan(null)) }, [])
  if (plan === undefined) return null
  if (plan === null) {
    return (
      <Card className="flex flex-wrap items-center gap-5 bg-gradient-to-br from-indigo-50 to-white sm:flex-nowrap dark:from-indigo-950/40 dark:to-slate-900">
        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 to-violet-600 text-white"><IconCalendar size={22} /></span>
        <div className="flex-1">
          <p className="font-semibold">Have an interview coming up?</p>
          <p className="text-sm text-slate-600 dark:text-slate-400">Set the date and your coach builds a day-by-day plan from your own scores.</p>
        </div>
        <Button onClick={() => navigate('/plan')}>Plan my prep <IconArrowRight size={16} /></Button>
      </Card>
    )
  }
  const today = todayIso()
  const next = plan.plan?.days.filter((d) => d.date >= today).flatMap((d) => d.tasks.map((t) => ({ ...t, date: d.date }))).find((t) => t.status === 'todo' || t.status === 'in_progress')
  async function go() {
    if (!plan || !next) return navigate('/plan')
    setBusy(true)
    try {
      const { url } = await api<{ url: string }>('POST', `/plans/${plan.id}/tasks/${next.id}/start`)
      navigate(url)
    } catch { navigate('/plan') }
  }
  return (
    <Card className="flex flex-wrap items-center gap-5 sm:flex-nowrap">
      <div className="flex-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-indigo-600 dark:text-indigo-400">
          Next up · {plan.title} · {plan.days_left <= 0 ? 'interview today' : `${plan.days_left} days left`}
        </p>
        {plan.status === 'building' ? (
          <p className="mt-1 flex items-center gap-2 font-medium"><Spinner className="text-indigo-600" />Your coach is building your plan…</p>
        ) : next ? (
          <>
            <p className="mt-1 font-semibold">{next.title} <span className="font-normal text-slate-400">· {next.minutes} min</span></p>
            <p className="text-sm text-slate-500 dark:text-slate-400">{next.why}</p>
          </>
        ) : (
          <p className="mt-1 font-medium">You're all caught up. Nice work.</p>
        )}
        {plan.proposal && <p className="mt-2 text-sm text-indigo-700 dark:text-indigo-300">Your coach suggested an update to your plan.</p>}
      </div>
      <div className="flex gap-2">
        <Button variant="secondary" onClick={() => navigate('/plan')}>View plan</Button>
        {next && plan.status === 'active' && <Button onClick={go} loading={busy}>Start <IconArrowRight size={16} /></Button>}
      </div>
    </Card>
  )
}
