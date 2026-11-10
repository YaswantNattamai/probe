import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../lib/api'
import type { CandidateProfile, Experience, ProfileOut, Project, ResumeOut } from '../lib/types'
import { Button, Card, ErrorText, Field, Input, TextArea } from '../ui'

const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean)
const commas = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean)

export default function Profile() {
  const [profile, setProfile] = useState<CandidateProfile | null>(null)
  const [meta, setMeta] = useState<ProfileOut | null>(null)
  const [resume, setResume] = useState<ResumeOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const load = useCallback(async () => {
    try {
      const p = await api<ProfileOut>('GET', '/profile')
      setMeta(p)
      setProfile(p.profile)
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) setError((e as Error).message)
    }
  }, [])

  useEffect(() => { load() }, [load])

  // Poll the parse job until it finishes.
  useEffect(() => {
    if (!resume || resume.status === 'done' || resume.status === 'failed') return
    const t = window.setTimeout(async () => {
      const r = await api<ResumeOut>('GET', `/resumes/${resume.id}`)
      setResume(r)
      if (r.status === 'done') load()
    }, 1500)
    return () => window.clearTimeout(t)
  }, [resume, load])

  async function upload(file: File) {
    setError(null)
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
    try {
      const p = await api<ProfileOut>('PUT', '/profile', profile)
      setMeta(p)
      setSaved(true)
      window.setTimeout(() => setSaved(false), 2000)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const set = (patch: Partial<CandidateProfile>) => profile && setProfile({ ...profile, ...patch })
  const setProject = (i: number, patch: Partial<Project>) =>
    profile && set({ projects: profile.projects.map((p, j) => (j === i ? { ...p, ...patch } : p)) })
  const setExp = (i: number, patch: Partial<Experience>) =>
    profile && set({ experience: profile.experience.map((x, j) => (j === i ? { ...x, ...patch } : x)) })

  const parsing = resume && (resume.status === 'pending' || resume.status === 'processing')

  return (
    <div className="space-y-6">
      <Card>
        <h2 className="mb-2 font-semibold">1. Upload your resume</h2>
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">Text-based PDF, at most 5 MB and 4 pages.</p>
        <input type="file" accept="application/pdf"
          onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
        {parsing && <p className="mt-3 text-sm text-indigo-700 dark:text-indigo-300">Reading your resume…</p>}
        {resume?.status === 'failed' && <ErrorText error={resume.error} />}
        <ErrorText error={error} />
      </Card>

      {profile && (
        <Card className="space-y-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="font-semibold">2. Review your profile</h2>
              <p className="text-sm text-slate-600 dark:text-slate-400">
                The interviewer only asks about what is here. Fix anything the AI got wrong.
                {meta && ` (version ${meta.version}, ${meta.origin})`}
              </p>
            </div>
            <div className="flex items-center gap-3">
              {saved && <span className="text-sm text-green-700 dark:text-green-400">Saved</span>}
              <Button onClick={save}>Save profile</Button>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name"><Input value={profile.name} onChange={(e) => set({ name: e.target.value })} /></Field>
            <Field label="Skills (comma-separated)">
              <Input value={profile.skills.join(', ')} onChange={(e) => set({ skills: commas(e.target.value) })} />
            </Field>
          </div>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="font-medium">Projects</h3>
              <Button variant="secondary" onClick={() => set({ projects: [...profile.projects,
                { name: '', description: '', tech_stack: [], role: '', claimed_impact: [] }] })}>
                Add project
              </Button>
            </div>
            {profile.projects.map((p, i) => (
              <div key={i} className="space-y-2 rounded-lg border border-slate-200 dark:border-slate-800 p-3">
                <div className="grid gap-2 sm:grid-cols-3">
                  <Field label="Name"><Input value={p.name} onChange={(e) => setProject(i, { name: e.target.value })} /></Field>
                  <Field label="Your role"><Input value={p.role} onChange={(e) => setProject(i, { role: e.target.value })} /></Field>
                  <Field label="Tech stack (comma-separated)">
                    <Input value={p.tech_stack.join(', ')} onChange={(e) => setProject(i, { tech_stack: commas(e.target.value) })} />
                  </Field>
                </div>
                <Field label="Description">
                  <TextArea rows={2} value={p.description} onChange={(e) => setProject(i, { description: e.target.value })} />
                </Field>
                <Field label="Claimed impact (one per line)">
                  <TextArea rows={2} value={p.claimed_impact.join('\n')}
                    onChange={(e) => setProject(i, { claimed_impact: lines(e.target.value) })} />
                </Field>
                <Button variant="danger" onClick={() => set({ projects: profile.projects.filter((_, j) => j !== i) })}>
                  Remove
                </Button>
              </div>
            ))}
          </section>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="font-medium">Experience</h3>
              <Button variant="secondary" onClick={() => set({ experience: [...profile.experience,
                { organization: '', role: '', start: '', end: '', highlights: [] }] })}>
                Add experience
              </Button>
            </div>
            {profile.experience.map((x, i) => (
              <div key={i} className="space-y-2 rounded-lg border border-slate-200 dark:border-slate-800 p-3">
                <div className="grid gap-2 sm:grid-cols-2">
                  <Field label="Organization"><Input value={x.organization} onChange={(e) => setExp(i, { organization: e.target.value })} /></Field>
                  <Field label="Role"><Input value={x.role} onChange={(e) => setExp(i, { role: e.target.value })} /></Field>
                </div>
                <Field label="Highlights (one per line)">
                  <TextArea rows={2} value={x.highlights.join('\n')} onChange={(e) => setExp(i, { highlights: lines(e.target.value) })} />
                </Field>
                <Button variant="danger" onClick={() => set({ experience: profile.experience.filter((_, j) => j !== i) })}>
                  Remove
                </Button>
              </div>
            ))}
          </section>

          <Field label="Achievements (one per line)">
            <TextArea rows={3} value={profile.achievements.join('\n')}
              onChange={(e) => set({ achievements: lines(e.target.value) })} />
          </Field>

          <div className="flex justify-end gap-3">
            <Button onClick={save}>Save profile</Button>
            <Link to="/interviews/new"><Button variant="secondary">Start an interview →</Button></Link>
          </div>
        </Card>
      )}
    </div>
  )
}
