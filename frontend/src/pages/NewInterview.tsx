import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { INTERVIEW_TYPES, type SessionDetail } from '../lib/types'
import { Button, Card, ErrorText, Field } from '../ui'

const select = 'w-full rounded-lg border border-slate-300 px-3 py-2 text-sm'

export default function NewInterview() {
  const navigate = useNavigate()
  const [form, setForm] = useState({
    interview_type: 'project_deep_dive',
    difficulty: 'medium',
    persona: 'friendly',
    duration_minutes: 15,
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function start() {
    setBusy(true)
    setError(null)
    try {
      const s = await api<SessionDetail>('POST', '/sessions', form)
      navigate(`/interviews/${s.id}`)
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
      <Field label={`Duration: ${form.duration_minutes} minutes`}>
        <input type="range" min={5} max={45} step={5} className="w-full" value={form.duration_minutes}
          onChange={(e) => setForm({ ...form, duration_minutes: Number(e.target.value) })} />
      </Field>
      <ErrorText error={error} />
      <Button onClick={start} disabled={busy} className="w-full">
        {busy ? 'Preparing questions from your resume…' : 'Start interview'}
      </Button>
    </Card>
  )
}
