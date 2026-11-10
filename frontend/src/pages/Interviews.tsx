import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { INTERVIEW_TYPES, type Page, type SessionOut } from '../lib/types'
import { Button, Card, ErrorText } from '../ui'

export default function Interviews() {
  const [page, setPage] = useState<Page<SessionOut> | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api<Page<SessionOut>>('GET', '/sessions?limit=50').then(setPage).catch((e) => setError(e.message))
  }, [])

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
              </div>
            </div>
            <div className="flex items-center gap-3">
              <span className="rounded bg-slate-100 dark:bg-slate-800 px-2 py-0.5 text-xs">{s.status}</span>
              {(s.status === 'ready' || s.status === 'active') && (
                <Link className="text-indigo-700 dark:text-indigo-300" to={`/interviews/${s.id}`}>Continue</Link>
              )}
              {s.status === 'ended' && (
                <Link className="text-indigo-700 dark:text-indigo-300" to={`/interviews/${s.id}/report`}>Report</Link>
              )}
            </div>
          </li>
        ))}
      </ul>
    </Card>
  )
}
