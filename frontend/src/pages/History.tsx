import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { DIMENSIONS, INTERVIEW_TYPES, type Dimension, type HistoryOut } from '../lib/types'
import { Card, ErrorText } from '../ui'

type Series = 'overall' | Dimension
const SERIES_LABEL: Record<Series, string> = {
  overall: 'Overall', clarity: 'Clarity', depth: 'Depth', ownership: 'Ownership', impact: 'Impact', structure: 'Structure',
}
// Single series at a time -> one hue, no legend needed. Colours are CSS variables
// (index.css) so dark mode uses its own stepped values.
const LINE = 'var(--chart-series)'

interface Point { date: string; label: string; value: number | null }

function TrendChart({ points, name }: { points: Point[]; name: string }) {
  const [hover, setHover] = useState<number | null>(null)
  const W = 640, H = 220, L = 32, R = 16, T = 12, B = 28
  const x = (i: number) => L + (points.length === 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (points.length - 1))
  const y = (v: number) => T + ((5 - v) / 4) * (H - T - B) // fixed 1..5 scale: scores never rescale
  const drawn = points.map((p, i) => ({ ...p, i })).filter((p) => p.value !== null) as (Point & { i: number; value: number })[]
  const path = drawn.map((p, k) => `${k ? 'L' : 'M'}${x(p.i)},${y(p.value)}`).join(' ')
  const h = hover !== null ? points[hover] : null

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img"
        aria-label={`${name} score over ${points.length} interviews`}
        onMouseLeave={() => setHover(null)}>
        {[1, 2, 3, 4, 5].map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} style={{ stroke: 'var(--chart-grid)' }} strokeWidth={1} />
            <text x={L - 8} y={y(v)} dy="0.32em" textAnchor="end" fontSize="11" style={{ fill: 'var(--chart-axis)' }}>{v}</text>
          </g>
        ))}
        {points.map((p, i) => (
          <text key={i} x={x(i)} y={H - 8} textAnchor="middle" fontSize="11" style={{ fill: 'var(--chart-axis)' }}>{p.label}</text>
        ))}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} style={{ stroke: 'var(--chart-crosshair)' }} strokeWidth={1} />}
        <path d={path} fill="none" style={{ stroke: LINE }} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {drawn.map((p) => (
          <circle key={p.i} cx={x(p.i)} cy={y(p.value)} r={4} style={{ fill: LINE, stroke: 'var(--chart-marker-ring)' }} strokeWidth={2} />
        ))}
        {/* Hit targets wider than the marks: one vertical band per session. */}
        {points.map((_, i) => (
          <rect key={i} x={x(i) - (W - L - R) / Math.max(points.length, 1) / 2} y={T}
            width={(W - L - R) / Math.max(points.length, 1)} height={H - T - B} fill="transparent"
            onMouseEnter={() => setHover(i)} />
        ))}
      </svg>
      {h && hover !== null && (
        <div className="pointer-events-none absolute top-0 rounded-md border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 px-2 py-1 text-xs shadow"
          style={{ left: `${(x(hover) / W) * 100}%`, transform: 'translateX(-50%)' }}>
          <div className="text-slate-500 dark:text-slate-400">{new Date(h.date).toLocaleDateString()}</div>
          <div className="font-medium">{name}: {h.value ?? 'not scored'}</div>
        </div>
      )}
    </div>
  )
}

export default function History() {
  const [data, setData] = useState<HistoryOut | null>(null)
  const [series, setSeries] = useState<Series>('overall')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api<HistoryOut>('GET', '/history').then(setData).catch((e) => setError(e.message))
  }, [])

  if (error) return <ErrorText error={error} />
  if (!data) return null
  if (data.points.length === 0)
    return <Card>No finished interviews yet. <Link className="text-indigo-700 dark:text-indigo-300" to="/interviews/new">Start one</Link>.</Card>

  const points: Point[] = data.points.map((p, i) => ({
    date: p.date,
    label: `#${i + 1}`,
    value: series === 'overall' ? p.overall_score : p.overall[series],
  }))

  return (
    <div className="space-y-6">
      {data.weakest && (
        <Card className="border-amber-200 dark:border-amber-900 bg-amber-50 dark:bg-amber-950">
          <div className="text-xs font-medium uppercase tracking-wide text-amber-800 dark:text-amber-300">Your most common weakness</div>
          <p className="mt-1 font-medium">{SERIES_LABEL[data.weakest.dimension]} (avg {data.weakest.average} / 5)</p>
          <p className="text-sm text-slate-700 dark:text-slate-300">{data.weakest.advice}</p>
          {data.most_missed_target && (
            <p className="mt-2 text-sm text-slate-700 dark:text-slate-300">
              The point interviewers most often had to ask about: <span className="font-medium">{data.most_missed_target}</span>.
            </p>
          )}
        </Card>
      )}

      <Card className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {(['overall', ...DIMENSIONS] as Series[]).map((s) => (
            <button key={s} onClick={() => setSeries(s)}
              className={`rounded-full border px-3 py-1 text-sm ${series === s
                ? 'border-indigo-600 bg-indigo-600 text-white' : 'border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300'}`}>
              {SERIES_LABEL[s]}
            </button>
          ))}
        </div>
        <h2 className="font-semibold">{SERIES_LABEL[series]} score per interview</h2>
        <TrendChart points={points} name={SERIES_LABEL[series]} />
      </Card>

      <Card>
        <h2 className="mb-3 font-semibold">All interviews</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-slate-500 dark:text-slate-400">
              <tr>
                <th className="py-2 pr-4">#</th><th className="pr-4">Date</th><th>Type</th>
                {DIMENSIONS.map((d) => <th key={d} className="text-right">{SERIES_LABEL[d]}</th>)}
                <th className="text-right">Overall</th><th />
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {data.points.map((p, i) => (
                <tr key={p.report_id} className="border-t border-slate-100 dark:border-slate-800">
                  <td className="py-2 pr-4">{i + 1}</td>
                  <td className="pr-4">{new Date(p.date).toLocaleDateString()}</td>
                  <td>{INTERVIEW_TYPES[p.interview_type]}</td>
                  {DIMENSIONS.map((d) => <td key={d} className="text-right">{p.overall[d] ?? '–'}</td>)}
                  <td className="text-right font-medium">{p.overall_score ?? '–'}</td>
                  <td className="text-right"><Link className="text-indigo-700 dark:text-indigo-300" to={`/interviews/${p.session_id}/report`}>Report</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
