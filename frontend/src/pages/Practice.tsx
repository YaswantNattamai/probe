import { useState } from 'react'
import { IconRefresh } from '../icons'
import { api } from '../lib/api'
import type { PracticeOut } from '../lib/types'
import { Button, ErrorText, TextArea } from '../ui'

const CLASS_LABEL: Record<string, string> = {
  complete: 'Complete',
  partially_correct: 'Partly there',
  vague: 'Vague',
  incorrect: 'Incorrect',
  off_topic: 'Off topic',
  non_answer: 'No answer',
}

const VERDICT_STYLE: Record<PracticeOut['verdict'], string> = {
  better: 'bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200',
  same: 'bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200',
  worse: 'bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200',
}
const VERDICT_LABEL = { better: 'Better', same: 'About the same', worse: 'Weaker' }

function Chip({ text, tone }: { text: string; tone: 'new' | 'kept' | 'missing' }) {
  const style = {
    new: 'border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-200',
    kept: 'border-slate-300 text-slate-700 dark:border-slate-700 dark:text-slate-300',
    missing: 'border-dashed border-slate-400 text-slate-500 dark:border-slate-600 dark:text-slate-400',
  }[tone]
  return <span className={`rounded-full border px-2 py-0.5 text-xs ${style}`}>{text}</span>
}

function Result({ attempt }: { attempt: PracticeOut }) {
  const kept = attempt.after.covered.filter((t) => !attempt.newly_covered.includes(t))
  return (
    <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded px-2 py-0.5 text-xs font-medium ${VERDICT_STYLE[attempt.verdict]}`}>
          {VERDICT_LABEL[attempt.verdict]}
        </span>
        <span className="text-xs text-slate-500 dark:text-slate-400">
          {CLASS_LABEL[attempt.before.classification] ?? attempt.before.classification} →{' '}
          {CLASS_LABEL[attempt.after.classification] ?? attempt.after.classification}
        </span>
      </div>
      <p>{attempt.feedback}</p>
      {(attempt.after.covered.length > 0 || attempt.still_missing.length > 0) && (
        <div className="flex flex-wrap gap-1.5" aria-label="Key points">
          {attempt.newly_covered.map((t) => <Chip key={t} text={`✓ ${t}`} tone="new" />)}
          {kept.map((t) => <Chip key={t} text={`✓ ${t}`} tone="kept" />)}
          {attempt.still_missing.map((t) => <Chip key={t} text={t} tone="missing" />)}
        </div>
      )}
    </div>
  )
}

/** Re-answer one question from the report; assessed the same way as the original answer. */
export function PracticeBox({
  reportId,
  turnIdx,
  history,
  onAttempt,
}: {
  reportId: string
  turnIdx: number
  history: PracticeOut[]
  onAttempt: (a: PracticeOut) => void
}) {
  const [open, setOpen] = useState(false)
  const [answer, setAnswer] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const latest = history[history.length - 1]

  async function submit() {
    if (!answer.trim()) return
    setBusy(true)
    setError(null)
    try {
      onAttempt(await api<PracticeOut>('POST', `/reports/${reportId}/practice`, { turn_idx: turnIdx, answer }))
      setAnswer('')
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!open && !latest) {
    return (
      <Button variant="secondary" onClick={() => setOpen(true)}><IconRefresh size={16} />Practise this answer</Button>
    )
  }
  return (
    <div className="space-y-2">
      {latest && (
        <>
          <p className="font-medium">
            Your latest try{history.length > 1 ? ` (${history.length} attempts)` : ''}:
          </p>
          <p className="text-slate-600 dark:text-slate-400">{latest.answer}</p>
          <Result attempt={latest} />
        </>
      )}
      <TextArea
        rows={4}
        value={answer}
        maxLength={4000}
        placeholder="Answer the question again, as you would say it out loud…"
        aria-label="Your new answer"
        onChange={(e) => setAnswer(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit()
        }}
      />
      <ErrorText error={error} />
      <div className="flex items-center gap-3">
        <Button onClick={submit} disabled={busy || !answer.trim()}>
          {busy ? 'Checking…' : latest ? 'Try again' : 'Check my answer'}
        </Button>
        <span className="text-xs text-slate-500 dark:text-slate-400">Ctrl+Enter to submit</span>
      </div>
    </div>
  )
}
