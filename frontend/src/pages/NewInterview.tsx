import { useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { IconArrowLeft, IconCheck, IconClock, IconHeadphones, IconKeyboard, IconMic } from '../icons'
import { api, ApiError } from '../lib/api'
import { INTERVIEW_TYPES, SUBJECTS, type SessionDetail } from '../lib/types'
import { Alert, Button, Card, PageHeader, Segmented, useTitle } from '../ui'
import { TYPE_ICON } from './Interviews'

const TYPE_DESC: Record<string, string> = {
  project_deep_dive: 'Deep questions about the projects and experience on your resume.',
  behavioural: 'STAR-style questions about teamwork, conflict and ownership.',
  cs_fundamentals: 'DBMS, operating systems, networks, DSA and OOP concepts.',
  mixed: 'A campus technical round: a project, fundamentals, then behavioural.',
}

const PERSONAS = [
  { value: 'friendly', title: 'Friendly campus interviewer', desc: 'Encouraging, gives you room to think.' },
  { value: 'strict', title: 'Strict senior engineer', desc: 'Challenges claims and pushes for specifics.' },
  { value: 'hr', title: 'HR interviewer', desc: 'Focuses on communication and motivation.' },
]

function OptionCard({ selected, onClick, children }: { selected: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" role="radio" aria-checked={selected} onClick={onClick}
      className={`relative w-full rounded-xl border p-4 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${selected
        ? 'border-indigo-600 bg-indigo-50/60 ring-1 ring-indigo-600 dark:border-indigo-400 dark:bg-indigo-950/40 dark:ring-indigo-400'
        : 'border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700'}`}>
      {selected && (
        <span className="absolute right-3 top-3 flex h-5 w-5 items-center justify-center rounded-full bg-indigo-600 text-white dark:bg-indigo-500">
          <IconCheck size={12} />
        </span>
      )}
      {children}
    </button>
  )
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">{title}</h2>
        {hint && <p className="text-xs text-slate-500 dark:text-slate-400">{hint}</p>}
      </div>
      {children}
    </section>
  )
}

export default function NewInterview() {
  useTitle('New interview')
  const navigate = useNavigate()
  const [form, setForm] = useState({
    interview_type: 'project_deep_dive',
    difficulty: 'medium',
    persona: 'friendly',
    duration_minutes: 15,
  })
  const [subjects, setSubjects] = useState<string[]>(Object.keys(SUBJECTS))
  const [voice, setVoice] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [noProfile, setNoProfile] = useState(false)
  const asksFundamentals = form.interview_type === 'cs_fundamentals' || form.interview_type === 'mixed'

  useEffect(() => {
    api('GET', '/profile').catch((e) => setNoProfile(e instanceof ApiError && e.status === 404))
  }, [])

  function toggleSubject(key: string) {
    setSubjects((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }

  async function start() {
    setBusy(true)
    setError(null)
    try {
      const body = asksFundamentals ? { ...form, subjects } : form
      const s = await api<SessionDetail>('POST', '/sessions', body)
      navigate(`/interviews/${s.id}${voice ? '?mode=voice' : ''}`)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  const TypeIcon = TYPE_ICON[form.interview_type]
  return (
    <>
      <PageHeader title="New interview" description="Choose what to practise. You can pause or end at any time."
        back={<Link to="/interviews" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"><IconArrowLeft size={16} />Interviews</Link>} />

      {noProfile && (
        <div className="mb-6">
          <Alert tone="warning" title="Upload your resume first"
            action={<Link to="/profile"><Button size="sm">Go to profile</Button></Link>}>
            Every interview is tailored to your profile, so we need it before we can start.
          </Alert>
        </div>
      )}

      <div className="grid gap-8 lg:grid-cols-[1fr_20rem]">
        <Card className="space-y-8">
          <Section title="Interview type">
            <div role="radiogroup" aria-label="Interview type" className="grid gap-3 sm:grid-cols-2">
              {Object.entries(INTERVIEW_TYPES).map(([k, v]) => {
                const Icon = TYPE_ICON[k]
                return (
                  <OptionCard key={k} selected={form.interview_type === k} onClick={() => setForm({ ...form, interview_type: k })}>
                    <Icon size={20} className="text-indigo-600 dark:text-indigo-400" />
                    <p className="mt-3 pr-6 font-medium">{v}</p>
                    <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{TYPE_DESC[k]}</p>
                  </OptionCard>
                )
              })}
            </div>
          </Section>

          {asksFundamentals && (
            <Section title="Subjects" hint="Pick the ones you want to practise. Repeat interviews get new questions.">
              <div className="flex flex-wrap gap-2">
                {Object.entries(SUBJECTS).map(([k, label]) => {
                  const on = subjects.includes(k)
                  return (
                    <button key={k} type="button" aria-pressed={on} onClick={() => toggleSubject(k)}
                      className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm font-medium ring-1 ring-inset transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${on
                        ? 'bg-indigo-600 text-white ring-indigo-600 dark:bg-indigo-500 dark:ring-indigo-500'
                        : 'bg-white text-slate-700 ring-slate-300 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-300 dark:ring-slate-700'}`}>
                      {on && <IconCheck size={14} />}{label}
                    </button>
                  )
                })}
              </div>
              {subjects.length === 0 && <p className="text-xs text-slate-500 dark:text-slate-400">None selected: questions will cover all subjects.</p>}
            </Section>
          )}

          <div className="grid gap-8 sm:grid-cols-2">
            <Section title="Difficulty">
              <Segmented label="Difficulty" value={form.difficulty} onChange={(v) => setForm({ ...form, difficulty: v })}
                options={[{ value: 'easy', label: 'Easy' }, { value: 'medium', label: 'Medium' }, { value: 'hard', label: 'Hard' }]} />
            </Section>
            <Section title="Answer by">
              <Segmented label="Answer by" value={voice ? 'voice' : 'text'} onChange={(v) => setVoice(v === 'voice')}
                options={[
                  { value: 'voice', label: <><IconMic size={16} />Speaking</> },
                  { value: 'text', label: <><IconKeyboard size={16} />Typing</> },
                ]} />
            </Section>
          </div>

          <Section title="Interviewer">
            <div role="radiogroup" aria-label="Interviewer" className="grid gap-3 sm:grid-cols-3">
              {PERSONAS.map((p) => (
                <OptionCard key={p.value} selected={form.persona === p.value} onClick={() => setForm({ ...form, persona: p.value })}>
                  <p className="pr-6 text-sm font-medium">{p.title}</p>
                  <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{p.desc}</p>
                </OptionCard>
              ))}
            </div>
          </Section>

          <Section title="Duration">
            <Segmented label="Duration" value={form.duration_minutes} onChange={(v) => setForm({ ...form, duration_minutes: v })}
              options={[5, 10, 15, 20, 30, 45].map((m) => ({ value: m, label: `${m} min` }))} />
          </Section>
        </Card>

        <aside className="lg:sticky lg:top-24 lg:self-start">
          <Card className="space-y-5">
            <div className="flex items-center gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                <TypeIcon size={18} />
              </span>
              <div>
                <p className="font-medium">{INTERVIEW_TYPES[form.interview_type]}</p>
                <p className="text-xs text-slate-500 dark:text-slate-400"><span className="capitalize">{form.difficulty}</span> · {form.duration_minutes} min</p>
              </div>
            </div>
            <ul className="space-y-2.5 text-sm text-slate-600 dark:text-slate-400">
              <li className="flex gap-2"><IconClock size={16} className="mt-0.5 shrink-0" />The clock stops whenever you pause.</li>
              {voice ? (
                <li className="flex gap-2"><IconHeadphones size={16} className="mt-0.5 shrink-0" />Use headphones so the interviewer doesn't hear itself.</li>
              ) : (
                <li className="flex gap-2"><IconKeyboard size={16} className="mt-0.5 shrink-0" />Press Enter to send, Shift+Enter for a new line.</li>
              )}
              <li className="flex gap-2"><IconCheck size={16} className="mt-0.5 shrink-0" />Your feedback report is ready about a minute after you finish.</li>
            </ul>
            {error && <Alert tone="error">{error}</Alert>}
            <Button size="lg" className="w-full" onClick={start} loading={busy} disabled={noProfile}>
              {busy ? 'Preparing your interview…' : 'Start interview'}
            </Button>
          </Card>
        </aside>
      </div>
    </>
  )
}
