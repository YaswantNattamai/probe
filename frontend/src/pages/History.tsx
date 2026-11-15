import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { DIMENSIONS, INTERVIEW_TYPES, type Dimension, type HistoryOut } from '../lib/types'
import { IconChart, IconMessage, IconTarget } from '../icons'
import { Alert, Button, Card, EmptyState, PageHeader, SectionTitle, Skeleton, StatCard, useTitle } from '../ui'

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
  useTitle('Progress')
  const [data, setData] = useState<HistoryOut | null>(null)
  const [series, setSeries] = useState<Series>('overall')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api<HistoryOut>('GET', '/history').then(setData).catch((e) => setError(e.message))
  }, [])

  const header = <PageHeader title="Progress" description="How your scores change across interviews." />
  if (error) return <>{header}<Alert tone="error">{error}</Alert></>
  if (!data) return <>{header}<Card className="space-y-4"><Skeleton className="h-5 w-48" /><Skeleton className="h-48 w-full" /></Card></>
  if (data.points.length === 0)
    return (
      <>
        {header}
        <EmptyState icon={<IconChart />} title="No scores yet"
          action={<Link to="/interviews/new"><Button>Start an interview</Button></Link>}>
          Finish your first interview and your scores will start building a trend here.
        </EmptyState>
      </>
    )

  const points: Point[] = data.points.map((p, i) => ({
    date: p.date,
    label: `#${i + 1}`,
    value: series === 'overall' ? p.overall_score : p.overall[series],
  }))
  const scores = data.points.map((p) => p.overall_score).filter((v): v is number => v !== null)
  const first = scores[0], last = scores[scores.length - 1]
  const change = scores.length > 1 ? last - first : null

  return (
    <>
      {header}
      <div className="space-y-6">
        <div className="grid gap-4 sm:grid-cols-3">
          <StatCard label="Interviews" value={data.points.length} icon={<IconMessage size={16} />} />
          <StatCard label="Latest overall" value={last !== undefined ? last.toFixed(1) : '–'} hint="out of 5" icon={<IconChart size={16} />} />
          <StatCard label="Change since first" value={change === null ? '–' : `${change > 0 ? '+' : ''}${change.toFixed(1)}`}
            hint={change === null ? 'after two interviews' : change > 0 ? 'improving' : change < 0 ? 'below your first' : 'steady'} icon={<IconTarget size={16} />} />
        </div>

        {data.weakest && (
          <Card className="border-amber-200 bg-amber-50/60 dark:border-amber-900/60 dark:bg-amber-950/30">
            <p className="text-xs font-semibold uppercase tracking-wide text-amber-800 dark:text-amber-300">Focus area</p>
            <p className="mt-2 text-lg font-semibold">{SERIES_LABEL[data.weakest.dimension]} <span className="text-sm font-normal text-slate-500 dark:text-slate-400">· average {data.weakest.average} / 5</span></p>
            <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">{data.weakest.advice}</p>
            {data.most_missed_target && (
              <p className="mt-3 text-sm text-slate-700 dark:text-slate-300">
                The point interviewers most often had to ask you about: <span className="font-medium">{data.most_missed_target}</span>.
              </p>
            )}
          </Card>
        )}

        <Card>
          <SectionTitle title={`${SERIES_LABEL[series]} score per interview`} description="Hover a point for details." />
          <div className="mb-4 flex flex-wrap gap-2" role="radiogroup" aria-label="Score to show">
            {(['overall', ...DIMENSIONS] as Series[]).map((s) => (
              <button key={s} role="radio" aria-checked={series === s} onClick={() => setSeries(s)}
                className={`rounded-full px-3 py-1 text-sm font-medium ring-1 ring-inset transition ${series === s
                  ? 'bg-indigo-600 text-white ring-indigo-600' : 'text-slate-700 ring-slate-300 hover:bg-slate-50 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800'}`}>
                {SERIES_LABEL[s]}
              </button>
            ))}
          </div>
          <TrendChart points={points} name={SERIES_LABEL[series]} />
        </Card>

        <Card className="p-0">
          <div className="p-6 pb-2"><SectionTitle title="All interviews" /></div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-y border-slate-100 bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-400">
                <tr>
                  <th className="px-6 py-3 font-medium">#</th><th className="pr-4 font-medium">Date</th><th className="font-medium">Type</th>
                  {DIMENSIONS.map((d) => <th key={d} className="px-2 text-right font-medium">{SERIES_LABEL[d]}</th>)}
                  <th className="px-2 text-right font-medium">Overall</th><th className="px-6" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums dark:divide-slate-800">
                {[...data.points].reverse().map((p) => {
                  const n = data.points.indexOf(p) + 1
                  return (
                    <tr key={p.report_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                      <td className="px-6 py-3 text-slate-500 dark:text-slate-400">{n}</td>
                      <td className="pr-4">{new Date(p.date).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })}</td>
                      <td className="whitespace-nowrap">{INTERVIEW_TYPES[p.interview_type]}</td>
                      {DIMENSIONS.map((d) => <td key={d} className="px-2 text-right text-slate-600 dark:text-slate-400">{p.overall[d] ?? '–'}</td>)}
                      <td className="px-2 text-right font-semibold">{p.overall_score ?? '–'}</td>
                      <td className="px-6 text-right">
                        <Link className="font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400" to={`/interviews/${p.session_id}/report`}>View</Link>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </>
  )
}
