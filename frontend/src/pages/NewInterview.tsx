import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { INTERVIEW_TYPES, SUBJECTS, type SessionDetail } from '../lib/types'
import { Button, Card, ErrorText, Field } from '../ui'

const select = 'w-full bg-white dark:bg-slate-950 rounded-lg border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm'

export default function NewInterview() {
  const navigate = useNavigate()
  const [form, setForm] = useState({
    interview_type: 'project_deep_dive',
    difficulty: 'medium',
    persona: 'friendly',
    duration_minutes: 15,
  })
  const [subjects, setSubjects] = useState<string[]>(Object.keys(SUBJECTS))
  const [voice, setVoice] = useState(true)
  const asksFundamentals = form.interview_type === 'cs_fundamentals' || form.interview_type === 'mixed'

  function toggleSubject(key: string) {
    setSubjects((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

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

  return (
    <Card className="mx-auto max-w-lg space-y-4">
      <h2 className="font-semibold">New interview</h2>
      <Field label="Interview type">
        <select className={select} value={form.interview_type}
          onChange={(e) => setForm({ ...form, interview_type: e.target.value })}>
          {Object.entries(INTERVIEW_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </Field>
      {asksFundamentals && (
        <fieldset>
          <legend className="mb-1 text-sm font-medium">CS subjects to ask about</legend>
          <div className="flex flex-wrap gap-2">
            {Object.entries(SUBJECTS).map(([k, label]) => {
              const on = subjects.includes(k)
              return (
                <button key={k} type="button" aria-pressed={on} onClick={() => toggleSubject(k)}
                  className={`rounded-full border px-3 py-1 text-sm ${on
                    ? 'border-indigo-600 bg-indigo-50 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200'
                    : 'border-slate-300 text-slate-600 dark:border-slate-700 dark:text-slate-400'}`}>
                  {on ? '✓ ' : ''}{label}
                </button>
              )
            })}
          </div>
          {subjects.length === 0 && (
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">None selected: questions will cover all subjects.</p>
          )}
        </fieldset>
      )}
      <div className="grid grid-cols-2 gap-4">
        <Field label="Difficulty">
          <select className={select} value={form.difficulty}
            onChange={(e) => setForm({ ...form, difficulty: e.target.value })}>
            <option value="easy">Easy</option>
            <option value="medium">Medium</option>
            <option value="hard">Hard</option>
          </select>
        </Field>
        <Field label="Interviewer">
          <select className={select} value={form.persona}
            onChange={(e) => setForm({ ...form, persona: e.target.value })}>
            <option value="friendly">Friendly campus interviewer</option>
            <option value="strict">Strict senior engineer</option>
            <option value="hr">HR interviewer</option>
          </select>
        </Field>
      </div>
      <Field label="Answer by">
        <div className="flex gap-2">
          {[true, false].map((v) => (
            <button key={String(v)} type="button" onClick={() => setVoice(v)}
              className={`flex-1 rounded-lg border px-3 py-2 text-sm ${voice === v
                ? 'border-indigo-600 bg-indigo-50 dark:bg-indigo-950 text-indigo-800 dark:text-indigo-200' : 'border-slate-300 dark:border-slate-700'}`}>
              {v ? 'Speaking (voice)' : 'Typing (text)'}
            </button>
          ))}
        </div>
      </Field>
      <Field label={`Duration: ${form.duration_minutes} minutes`}>
        <input type="range" min={5} max={45} step={5} className="w-full" value={form.duration_minutes}
          onChange={(e) => setForm({ ...form, duration_minutes: Number(e.target.value) })} />
      </Field>
      <ErrorText error={error} />
      <Button onClick={start} disabled={busy} className="w-full">
        {busy
          ? form.interview_type === 'cs_fundamentals' ? 'Preparing questions…' : 'Preparing questions from your resume…'
          : 'Start interview'}
      </Button>
    </Card>
  )
}
