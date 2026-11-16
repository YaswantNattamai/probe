import { useState, type FormEvent } from 'react'
import { IconCheck, IconPlus, IconX } from '../icons'
import { SUBJECTS } from '../lib/types'
import { Badge, Input, Segmented } from '../ui'

export interface CatalogueSubject {
  key: string
  label: string
  topics: { title: string; level: number }[]
}

export interface TopicChoice {
  mode: 'mix' | 'choose'
  subjects: string[]
  topics: string[]
  custom: string[]
}

const LEVEL: Record<number, { label: string; tone: 'green' | 'blue' | 'amber' }> = {
  1: { label: 'Easy', tone: 'green' },
  2: { label: 'Medium', tone: 'blue' },
  3: { label: 'Hard', tone: 'amber' },
}
const MAX_CUSTOM = 5

/** Subjects to mix from, or exact topics plus your own. `capacity` = topics that fit the duration. */
export function TopicPicker({ value, onChange, catalogue, capacity }: {
  value: TopicChoice
  onChange: (v: TopicChoice) => void
  catalogue: CatalogueSubject[] | null
  capacity: number
}) {
  const [draft, setDraft] = useState('')
  const [open, setOpen] = useState<string | null>(catalogue?.[0]?.key ?? 'dbms')
  const count = value.topics.length + value.custom.length
  const full = count >= capacity

  function toggleSubject(key: string) {
    const s = value.subjects.includes(key) ? value.subjects.filter((k) => k !== key) : [...value.subjects, key]
    onChange({ ...value, subjects: s })
  }
  function toggleTopic(title: string) {
    const on = value.topics.includes(title)
    if (!on && full) return
    onChange({ ...value, topics: on ? value.topics.filter((t) => t !== title) : [...value.topics, title] })
  }
  function addCustom(e: FormEvent) {
    e.preventDefault()
    const t = draft.trim().replace(/\s+/g, ' ')
    if (t.length < 2 || full || value.custom.length >= MAX_CUSTOM) return
    if (!value.custom.some((c) => c.toLowerCase() === t.toLowerCase())) onChange({ ...value, custom: [...value.custom, t] })
    setDraft('')
  }

  const chip = (on: boolean) =>
    `inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm font-medium ring-1 ring-inset transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${on
      ? 'bg-indigo-600 text-white ring-indigo-600 dark:bg-indigo-500 dark:ring-indigo-500'
      : 'bg-white text-slate-700 ring-slate-300 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-300 dark:ring-slate-700'}`

  return (
    <div className="space-y-4">
      <Segmented label="How to pick questions" value={value.mode} onChange={(mode) => onChange({ ...value, mode })}
        options={[{ value: 'mix', label: 'Mix from subjects' }, { value: 'choose', label: 'Choose topics' }]} />

      {value.mode === 'mix' ? (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2">
            {Object.entries(SUBJECTS).map(([k, label]) => {
              const on = value.subjects.includes(k)
              return (
                <button key={k} type="button" aria-pressed={on} onClick={() => toggleSubject(k)} className={chip(on)}>
                  {on && <IconCheck size={14} />}{label}
                </button>
              )
            })}
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {value.subjects.length === 0 ? 'None selected: questions will cover all subjects.' : 'Questions are picked to match your difficulty, avoiding ones you were asked recently.'}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex items-center justify-between text-sm">
            <span className="text-slate-600 dark:text-slate-400">
              Pick the exact topics you want to be asked about.
            </span>
            <Badge tone={full ? 'amber' : 'indigo'}>{count} of {capacity} selected</Badge>
          </div>

          <div className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
            {!catalogue && <p className="p-4 text-sm text-slate-500">Loading topics…</p>}
            {catalogue?.map((s) => {
              const picked = s.topics.filter((t) => value.topics.includes(t.title)).length
              const expanded = open === s.key
              return (
                <div key={s.key}>
                  <button type="button" onClick={() => setOpen(expanded ? null : s.key)} aria-expanded={expanded}
                    className="flex w-full items-center justify-between px-4 py-3 text-left text-sm font-medium hover:bg-slate-50 dark:hover:bg-slate-800/50">
                    <span>{s.label}</span>
                    <span className="flex items-center gap-2">
                      {picked > 0 && <Badge tone="indigo">{picked} selected</Badge>}
                      <span className={`text-slate-400 transition-transform ${expanded ? 'rotate-90' : ''}`} aria-hidden="true">›</span>
                    </span>
                  </button>
                  {expanded && (
                    <ul className="grid gap-1 px-2 pb-3 sm:grid-cols-2">
                      {s.topics.map((t) => {
                        const on = value.topics.includes(t.title)
                        const disabled = !on && full
                        const raw = t.title.split(':').slice(1).join(':').trim() || t.title
                        const name = raw[0].toUpperCase() + raw.slice(1)
                        return (
                          <li key={t.title}>
                            <label className={`flex items-center gap-3 rounded-lg px-2 py-2 text-sm ${disabled ? 'opacity-50' : 'cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/50'}`}>
                              <input type="checkbox" checked={on} disabled={disabled} onChange={() => toggleTopic(t.title)}
                                className="h-4 w-4 rounded border-slate-300 accent-indigo-600" />
                              <span className="flex-1">{name}</span>
                              <Badge tone={LEVEL[t.level].tone}>{LEVEL[t.level].label}</Badge>
                            </label>
                          </li>
                        )
                      })}
                    </ul>
                  )}
                </div>
              )
            })}
          </div>

          <div className="space-y-2">
            <p className="text-sm font-medium text-slate-700 dark:text-slate-300">Your own topics</p>
            <form onSubmit={addCustom} className="flex gap-2">
              <Input value={draft} maxLength={80} onChange={(e) => setDraft(e.target.value)}
                placeholder="e.g. Java collections, REST APIs, Git branching" aria-label="Add your own topic"
                disabled={full || value.custom.length >= MAX_CUSTOM} />
              <button type="submit" disabled={draft.trim().length < 2 || full || value.custom.length >= MAX_CUSTOM}
                className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-lg bg-white px-3 text-sm font-medium text-slate-800 shadow-sm ring-1 ring-inset ring-slate-300 hover:bg-slate-50 disabled:opacity-50 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700">
                <IconPlus size={14} />Add
              </button>
            </form>
            {value.custom.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {value.custom.map((c) => (
                  <span key={c} className="inline-flex items-center gap-1 rounded-full bg-violet-50 py-1 pl-3 pr-1 text-sm text-violet-800 ring-1 ring-inset ring-violet-600/20 dark:bg-violet-950 dark:text-violet-200">
                    {c}
                    <button type="button" aria-label={`Remove ${c}`} onClick={() => onChange({ ...value, custom: value.custom.filter((x) => x !== c) })}
                      className="rounded-full p-1 hover:bg-violet-100 dark:hover:bg-violet-900"><IconX size={12} /></button>
                  </span>
                ))}
              </div>
            )}
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Any CS or software topic. The AI writes the question and the key points it will listen for.
            </p>
          </div>
          {full && <p className="text-xs text-amber-700 dark:text-amber-400">That's the most that fit this duration. Choose a longer interview to add more.</p>}
        </div>
      )}
    </div>
  )
}
