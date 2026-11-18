import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { IconCode, IconUsers } from '../icons'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { GUEST_NAME_KEY, saveRoomToken } from '../lib/rooms'
import { ThemeToggle } from '../lib/theme'
import type { InviteOut, RoomToken } from '../lib/types'
import { Alert, Button, Card, Field, Input, Logo, Spinner, useTitle } from '../ui'

function savedName(fallback: string): string {
  try {
    return localStorage.getItem(GUEST_NAME_KEY) || fallback
  } catch {
    return fallback
  }
}

export default function JoinRoom() {
  const { invite = '' } = useParams()
  const navigate = useNavigate()
  const { user } = useAuth()
  const [info, setInfo] = useState<InviteOut | null>(null)
  const [missing, setMissing] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useTitle(info ? `Join ${info.title}` : 'Join a practice room')

  useEffect(() => {
    api<InviteOut>('GET', `/rooms/invite/${invite}`).then(setInfo).catch(() => setMissing(true))
  }, [invite])
  useEffect(() => {
    setName((n) => n || savedName(user?.email.split('@')[0] ?? ''))
  }, [user])

  async function join(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const t = await api<RoomToken>('POST', `/rooms/invite/${invite}/join`, { name: name.trim() })
      saveRoomToken(t, invite)
      try { localStorage.setItem(GUEST_NAME_KEY, name.trim()) } catch { /* convenience only */ }
      navigate(`/room/${t.room_id}`)
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="mx-auto flex h-16 w-full max-w-5xl items-center justify-between px-4 sm:px-6">
        <Link to="/"><Logo /></Link>
        <ThemeToggle />
      </header>
      <main className="flex flex-1 items-center justify-center px-4 pb-16">
        <div className="w-full max-w-md">
          {!info && !missing && <div className="flex justify-center"><Spinner size={24} className="text-indigo-600" /></div>}
          {missing && (
            <Alert tone="error" title="This invite link doesn't work">
              It may be mistyped, or the room was deleted. Ask the host for a new link.
            </Alert>
          )}
          {info && (
            <Card className="p-8">
              <div className="flex flex-col items-center text-center">
                <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 to-violet-600 text-white shadow-lg shadow-indigo-500/20">
                  <IconCode size={26} />
                </span>
                <p className="mt-5 text-sm text-slate-500 dark:text-slate-400">{info.host_name} invited you to</p>
                <h1 className="mt-1 text-2xl font-semibold tracking-tight">{info.title}</h1>
                <p className="mt-2 flex items-center gap-1.5 text-sm text-slate-500 dark:text-slate-400">
                  <IconUsers size={14} />A shared code editor for a mock interview
                </p>
              </div>
              {info.status === 'ended' ? (
                <div className="mt-8"><Alert tone="info" title="This room has ended">The host closed it. Ask them for a new link.</Alert></div>
              ) : (
                <form onSubmit={join} className="mt-8 space-y-4">
                  {error && <Alert tone="error">{error}</Alert>}
                  <Field label="Your name" hint="This is how others in the room will see you.">
                    <Input value={name} maxLength={40} required autoFocus placeholder="e.g. Ravi"
                      onChange={(e) => setName(e.target.value)} />
                  </Field>
                  <Button type="submit" size="lg" className="w-full" loading={busy} disabled={!name.trim()}>Join room</Button>
                  <p className="text-center text-xs text-slate-500 dark:text-slate-400">No account needed. Everyone in the room can see and edit the code.</p>
                </form>
              )}
            </Card>
          )}
        </div>
      </main>
    </div>
  )
}
