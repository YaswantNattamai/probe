import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { IconArrowRight, IconCheck, IconFile, IconPlus, IconTrash, IconUpload } from '../icons'
import { api, ApiError } from '../lib/api'
import type { CandidateProfile, Experience, ProfileOut, Project, ResumeOut } from '../lib/types'
import {
  Alert, Badge, Button, Card, Field, IconButton, Input, PageHeader, SectionTitle, Skeleton, Spinner, TextArea, useTitle, useToast,
} from '../ui'

const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean)
const commas = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean)

function Dropzone({ onFile, busy }: { onFile: (f: File) => void; busy: boolean }) {
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setOver(true) }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault()
        setOver(false)
        const f = e.dataTransfer.files?.[0]
        if (f) onFile(f)
      }}
      className={`flex flex-col items-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition ${over
        ? 'border-indigo-500 bg-indigo-50 dark:bg-indigo-950/40' : 'border-slate-300 dark:border-slate-700'}`}>
      <span className="flex h-12 w-12 items-center justify-center rounded-full bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
        {busy ? <Spinner size={22} /> : <IconUpload size={22} />}
      </span>
      <p className="mt-4 font-medium">{busy ? 'Reading your resume…' : 'Drop your resume here'}</p>
      <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
        {busy ? 'This takes a few seconds.' : 'Text-based PDF · up to 5 MB and 4 pages'}
      </p>
      {!busy && (
        <>
          <Button variant="secondary" className="mt-5" onClick={() => input.current?.click()}>Choose a file</Button>
          <input ref={input} type="file" accept="application/pdf" className="sr-only" aria-label="Resume PDF"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) onFile(f)
              e.target.value = ''
            }} />
        </>
      )}
    </div>
  )
}

function ItemCard({ title, onRemove, children }: { title: string; onRemove: () => void; children: ReactNode }) {
  return (
    <div className="space-y-4 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
      <div className="flex items-center justify-between">
        <p className="font-medium">{title}</p>
        <IconButton label="Remove" onClick={onRemove}><IconTrash size={16} /></IconButton>
      </div>
      {children}
    </div>
  )
}

export default function Profile() {
  useTitle('Profile')
  const toast = useToast()
  const [profile, setProfile] = useState<CandidateProfile | null>(null)
  const [meta, setMeta] = useState<ProfileOut | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [resume, setResume] = useState<ResumeOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [replace, setReplace] = useState(false)

  const load = useCallback(async () => {
    try {
      const p = await api<ProfileOut>('GET', '/profile')
      setMeta(p)
      setProfile(p.profile)
      setDirty(false)
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) setError((e as Error).message)
    } finally {
      setLoaded(true)
    }
  }, [])

  useEffect(() => { load() }, [load])

  // Poll the parse job until it finishes.
  useEffect(() => {
    if (!resume || resume.status === 'done' || resume.status === 'failed') return
    const t = window.setTimeout(async () => {
      try {
        const r = await api<ResumeOut>('GET', `/resumes/${resume.id}`)
        setResume(r)
        if (r.status === 'done') {
          await load()
          setReplace(false)
          toast('success', 'Resume read. Review your profile below.')
        }
      } catch (e) {
        setError((e as Error).message)
      }
    }, 1500)
    return () => window.clearTimeout(t)
  }, [resume, load, toast])

  // Warn before leaving with unsaved edits.
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  async function upload(file: File) {
    setError(null)
    if (file.type && file.type !== 'application/pdf') {
      setError('Please upload a PDF file.')
      return
    }
    const form = new FormData()
    form.append('file', file)
    try {
      setResume(await api<ResumeOut>('POST', '/resumes', form))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  async function save() {
    if (!profile) return
    setSaving(true)
    try {
      const p = await api<ProfileOut>('PUT', '/profile', profile)
      setMeta(p)
      setDirty(false)
      toast('success', 'Profile saved.')
    } catch (e) {
      toast('error', (e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  const set = (patch: Partial<CandidateProfile>) => {
    if (!profile) return
    setProfile({ ...profile, ...patch })
    setDirty(true)
  }
  const setProject = (i: number, patch: Partial<Project>) =>
    profile && set({ projects: profile.projects.map((p, j) => (j === i ? { ...p, ...patch } : p)) })
  const setExp = (i: number, patch: Partial<Experience>) =>
    profile && set({ experience: profile.experience.map((x, j) => (j === i ? { ...x, ...patch } : x)) })

  const parsing = !!resume && (resume.status === 'pending' || resume.status === 'processing')
  const showUpload = !profile || replace || parsing

  return (
    <div className="pb-24">
      <PageHeader title="Your profile"
        description="The interviewer asks only about what's here, so make sure it's accurate."
        actions={profile && !showUpload && (
          <Button variant="secondary" onClick={() => setReplace(true)}><IconFile size={16} />Upload a new resume</Button>
        )} />

      <div className="space-y-6">
        {error && <Alert tone="error">{error}</Alert>}
        {resume?.status === 'failed' && <Alert tone="error" title="We couldn't read that resume">{resume.error}</Alert>}

        {!loaded ? (
          <Card className="space-y-4"><Skeleton className="h-5 w-40" /><Skeleton className="h-10 w-full" /><Skeleton className="h-24 w-full" /></Card>
        ) : showUpload ? (
          <Card>
            <SectionTitle title={profile ? 'Upload a new resume' : 'Start with your resume'}
              description={profile ? 'This creates a new profile version; your current one stays until it finishes.' : "We'll extract your projects, experience and skills. You'll review everything before any interview."}
              action={replace && !parsing ? <Button variant="ghost" size="sm" onClick={() => setReplace(false)}>Cancel</Button> : undefined} />
            <Dropzone onFile={upload} busy={parsing} />
          </Card>
        ) : null}

        {profile && !parsing && (
          <>
            <Alert tone="info">
              Check names, add your <strong>role</strong> on each project, and list real numbers under <strong>claimed impact</strong>.
              The interviewer will ask you to back them up.
            </Alert>

            <Card className="space-y-5">
              <SectionTitle title="About you"
                action={meta && <Badge tone="neutral">Version {meta.version} · {meta.origin === 'parsed' ? 'from resume' : 'edited'}</Badge>} />
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Name"><Input value={profile.name} onChange={(e) => set({ name: e.target.value })} /></Field>
                <Field label="Skills" hint="Comma-separated">
                  <Input value={profile.skills.join(', ')} onChange={(e) => set({ skills: commas(e.target.value) })} />
                </Field>
              </div>
            </Card>

            <Card className="space-y-4">
              <SectionTitle title="Projects" description="The main source of project deep-dive questions."
                action={<Button size="sm" variant="secondary" onClick={() => set({ projects: [...profile.projects,
                  { name: '', description: '', tech_stack: [], role: '', claimed_impact: [] }] })}><IconPlus size={14} />Add project</Button>} />
              {profile.projects.length === 0 && <p className="text-sm text-slate-500 dark:text-slate-400">No projects yet.</p>}
              {profile.projects.map((p, i) => (
                <ItemCard key={i} title={p.name || 'New project'} onRemove={() => set({ projects: profile.projects.filter((_, j) => j !== i) })}>
                  <div className="grid gap-4 sm:grid-cols-3">
                    <Field label="Name"><Input value={p.name} onChange={(e) => setProject(i, { name: e.target.value })} /></Field>
                    <Field label="Your role"><Input value={p.role} placeholder="e.g. Built the backend" onChange={(e) => setProject(i, { role: e.target.value })} /></Field>
                    <Field label="Tech stack" hint="Comma-separated">
                      <Input value={p.tech_stack.join(', ')} onChange={(e) => setProject(i, { tech_stack: commas(e.target.value) })} />
                    </Field>
                  </div>
                  <Field label="Description">
                    <TextArea rows={2} value={p.description} onChange={(e) => setProject(i, { description: e.target.value })} />
                  </Field>
                  <Field label="Claimed impact" hint="One per line, e.g. “Cut page load from 4 s to 1.2 s”">
                    <TextArea rows={2} value={p.claimed_impact.join('\n')}
                      onChange={(e) => setProject(i, { claimed_impact: lines(e.target.value) })} />
                  </Field>
                </ItemCard>
              ))}
            </Card>

            <Card className="space-y-4">
              <SectionTitle title="Experience" description="Internships, jobs and positions of responsibility."
                action={<Button size="sm" variant="secondary" onClick={() => set({ experience: [...profile.experience,
                  { organization: '', role: '', start: '', end: '', highlights: [] }] })}><IconPlus size={14} />Add experience</Button>} />
              {profile.experience.length === 0 && <p className="text-sm text-slate-500 dark:text-slate-400">No experience yet.</p>}
              {profile.experience.map((x, i) => (
                <ItemCard key={i} title={x.organization || 'New experience'} onRemove={() => set({ experience: profile.experience.filter((_, j) => j !== i) })}>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field label="Organization"><Input value={x.organization} onChange={(e) => setExp(i, { organization: e.target.value })} /></Field>
                    <Field label="Role"><Input value={x.role} onChange={(e) => setExp(i, { role: e.target.value })} /></Field>
                  </div>
                  <Field label="Highlights" hint="One per line">
                    <TextArea rows={2} value={x.highlights.join('\n')} onChange={(e) => setExp(i, { highlights: lines(e.target.value) })} />
                  </Field>
                </ItemCard>
              ))}
            </Card>

            <Card>
              <Field label="Achievements" hint="One per line">
                <TextArea rows={3} value={profile.achievements.join('\n')}
                  onChange={(e) => set({ achievements: lines(e.target.value) })} />
              </Field>
            </Card>
          </>
        )}
      </div>

      {profile && !parsing && (
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-slate-200 bg-white/90 backdrop-blur-md dark:border-slate-800 dark:bg-slate-950/90">
          <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
            <span className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400">
              {dirty ? <><span className="h-2 w-2 rounded-full bg-amber-500" aria-hidden="true" />Unsaved changes</> : <><IconCheck size={16} className="text-emerald-600" />All changes saved</>}
            </span>
            <div className="flex gap-2">
              <Button onClick={save} loading={saving} disabled={!dirty}>Save profile</Button>
              {!dirty && <Link to="/interviews/new"><Button variant="secondary">Start an interview <IconArrowRight size={16} /></Button></Link>}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
