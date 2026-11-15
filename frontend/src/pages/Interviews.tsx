import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { INTERVIEW_TYPES, SUBJECTS, type Page, type SessionOut } from '../lib/types'
import { Button, Card, ErrorText } from '../ui'

const STATUS_LABEL: Record<string, string> = {
  planning: 'preparing',
  ready: 'not started',
  active: 'in progress',
  paused: 'paused',
  ended: 'finished',
}

const isGenerating = (s: SessionOut) =>
  s.status === 'ended' && (s.report_status === 'pending' || s.report_status === 'processing')

export default function Interviews() {
  const [page, setPage] = useState<Page<SessionOut> | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(
    () => api<Page<SessionOut>>('GET', '/sessions?limit=50').then(setPage).catch((e) => setError(e.message)),
    [],
  )

  useEffect(() => {
    load()
  }, [load])

  // Reports are generated automatically when an interview ends; refresh the list until they're ready.
  const generating = page?.items.some(isGenerating) ?? false
  useEffect(() => {
    if (!generating) return
    const timer = window.setInterval(load, 3000)
    return () => window.clearInterval(timer)
  }, [generating, load])

  async function retry(reportId: string) {
    try {
      await api('POST', `/reports/${reportId}/retry`)
      await load()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <Card>
      <div className="mb-4 flex items-center justify-between">
        <h2 className="font-semibold">Your interviews</h2>
        <Link to="/interviews/new"><Button>New interview</Button></Link>
      </div>
      <ErrorText error={error} />
      {page?.items.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">No interviews yet.</p>}
      <ul className="divide-y divide-slate-100 dark:divide-slate-800">
        {page?.items.map((s) => (
          <li key={s.id} className="flex items-center justify-between py-3 text-sm">
            <div>
              <div className="font-medium">{INTERVIEW_TYPES[s.interview_type]}</div>
              <div className="text-slate-500 dark:text-slate-400">
                {new Date(s.created_at).toLocaleString()} · {s.duration_s / 60} min · {s.difficulty} · {s.persona}
                {s.subjects && s.subjects.length > 0 && ` · ${s.subjects.map((k) => SUBJECTS[k] ?? k).join(', ')}`}
              </div>
            </div>
            <div className="flex items-center gap-3">
              <span className="rounded bg-slate-100 dark:bg-slate-800 px-2 py-0.5 text-xs">
                {STATUS_LABEL[s.status] ?? s.status}
              </span>
              {(s.status === 'ready' || s.status === 'active' || s.status === 'paused') && (
                <Link className="text-indigo-700 dark:text-indigo-300" to={`/interviews/${s.id}`}>Continue</Link>
              )}
              {isGenerating(s) && (
                <span className="flex items-center gap-2 text-slate-500 dark:text-slate-400">
                  <span className="h-3 w-3 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600 dark:border-slate-600 dark:border-t-indigo-400" />
                  Generating report…
                </span>
              )}
              {s.status === 'ended' && s.report_status === 'failed' && s.report_id && (
                <span className="flex items-center gap-2">
                  <span className="text-red-600 dark:text-red-400">Report failed</span>
                  <button
                    className="text-indigo-700 underline dark:text-indigo-300"
                    onClick={() => retry(s.report_id!)}
                  >
                    Try again
                  </button>
                </span>
              )}
              {s.status === 'ended' && (s.report_status === 'done' || !s.report_status) && (
                <Link className="text-indigo-700 dark:text-indigo-300" to={`/interviews/${s.id}/report`}>View report</Link>
              )}
            </div>
          </li>
        ))}
      </ul>
    </Card>
  )
}
