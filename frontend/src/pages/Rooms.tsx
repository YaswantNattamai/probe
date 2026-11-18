import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { IconCode, IconCopy, IconPlus, IconStop, IconTrash, IconUsers } from '../icons'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { inviteUrl } from '../lib/rooms'
import type { RoomOut } from '../lib/types'
import { Badge, Button, Card, Dialog, EmptyState, ErrorText, Field, Input, PageHeader, Skeleton, useTitle, useToast } from '../ui'

function when(iso: string) {
  return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
}

const STEPS = [
  { title: 'Create a room', text: 'Give it a name, like “Graphs mock round”.' },
  { title: 'Share the invite link', text: 'Friends join with just their name. No account needed.' },
  { title: 'Code together', text: 'Shared problem, live cursors, a timer, and Run for Python and JavaScript.' },
]

export default function Rooms() {
  useTitle('Practice rooms')
  const { user } = useAuth()
  const navigate = useNavigate()
  const toast = useToast()
  const [rooms, setRooms] = useState<RoomOut[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState(false)
  const [title, setTitle] = useState('Mock coding round')
  const [hostName, setHostName] = useState(user?.email.split('@')[0] ?? '')
  const [confirm, setConfirm] = useState<{ room: RoomOut; action: 'end' | 'delete' } | null>(null)

  const load = useCallback(() => api<RoomOut[]>('GET', '/rooms').then(setRooms).catch((e) => setError(e.message)), [])
  useEffect(() => { load() }, [load])

  async function create(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      const room = await api<RoomOut>('POST', '/rooms', { title, host_name: hostName || undefined })
      navigate(`/room/${room.id}`)
    } catch (err) {
      toast('error', (err as Error).message)
      setBusy(false)
    }
  }

  async function copy(room: RoomOut) {
    try {
      await navigator.clipboard.writeText(inviteUrl(room.invite_token))
      toast('success', 'Invite link copied. Send it to your friends.')
    } catch {
      toast('info', inviteUrl(room.invite_token))
    }
  }

  async function act() {
    if (!confirm) return
    const { room, action } = confirm
    try {
      if (action === 'end') await api('POST', `/rooms/${room.id}/end`)
      else await api('DELETE', `/rooms/${room.id}`)
      toast('success', action === 'end' ? 'Room ended. Everyone was disconnected.' : 'Room deleted.')
      setConfirm(null)
      load()
    } catch (err) {
      toast('error', (err as Error).message)
    }
  }

  return (
    <>
      <PageHeader title="Practice rooms"
        description="A shared code editor for mock coding rounds with friends: one of you asks, one of you solves."
        actions={rooms && rooms.length > 0 && <Button onClick={() => setCreating(true)}><IconPlus size={16} />New room</Button>} />

      <ErrorText error={error} />
      {rooms === null && !error ? (
        <Card className="space-y-5">
          {[0, 1].map((i) => (
            <div key={i} className="flex items-center gap-4"><Skeleton className="h-10 w-10 rounded-xl" /><div className="flex-1 space-y-2"><Skeleton className="h-4 w-48" /><Skeleton className="h-3 w-64" /></div></div>
          ))}
        </Card>
      ) : rooms?.length === 0 ? (
        <div className="space-y-6">
          <EmptyState icon={<IconUsers />} title="Practise coding interviews with friends"
            action={<Button size="lg" onClick={() => setCreating(true)}><IconPlus size={16} />Create your first room</Button>}>
            Real-time collaborative editing, like a shared VS Code, built for mock rounds.
          </EmptyState>
          <div className="grid gap-4 md:grid-cols-3">
            {STEPS.map((s, i) => (
              <Card key={s.title} className="p-5">
                <span className="text-xs font-semibold text-indigo-600 dark:text-indigo-400">STEP {i + 1}</span>
                <p className="mt-1 font-medium">{s.title}</p>
                <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{s.text}</p>
              </Card>
            ))}
          </div>
        </div>
      ) : (
        <Card className="divide-y divide-slate-100 p-0 dark:divide-slate-800">
          {rooms?.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-4 px-5 py-4 sm:flex-nowrap">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                <IconCode size={18} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="truncate font-medium">{r.title}</span>
                  {r.status === 'active' ? <Badge tone="green" dot>Open</Badge> : <Badge>Ended</Badge>}
                </div>
                <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                  Created {when(r.created_at)}{r.ended_at ? ` · ended ${when(r.ended_at)}` : ''}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {r.status === 'active' && (
                  <>
                    <Button size="sm" variant="ghost" onClick={() => copy(r)}><IconCopy size={14} />Invite link</Button>
                    <Button size="sm" variant="ghost" onClick={() => setConfirm({ room: r, action: 'end' })} aria-label={`End ${r.title}`}><IconStop size={14} /></Button>
                  </>
                )}
                {r.status === 'ended' && (
                  <Button size="sm" variant="ghost" onClick={() => setConfirm({ room: r, action: 'delete' })} aria-label={`Delete ${r.title}`}><IconTrash size={14} /></Button>
                )}
                <Link to={`/room/${r.id}`}><Button size="sm" variant="secondary">{r.status === 'active' ? 'Open' : 'Review'}</Button></Link>
              </div>
            </div>
          ))}
        </Card>
      )}

      <Dialog open={creating} onClose={() => setCreating(false)} title="New practice room"
        footer={<>
          <Button variant="secondary" onClick={() => setCreating(false)}>Cancel</Button>
          <Button type="submit" form="new-room" loading={busy}>Create and open</Button>
        </>}>
        <form id="new-room" onSubmit={create} className="space-y-4">
          <p>You'll get a link to share. Anyone with it can join and edit until you end the room.</p>
          <Field label="Room name"><Input value={title} maxLength={120} required onChange={(e) => setTitle(e.target.value)} autoFocus /></Field>
          <Field label="Your name" hint="Shown to the people you invite."><Input value={hostName} maxLength={40} onChange={(e) => setHostName(e.target.value)} /></Field>
        </form>
      </Dialog>

      <Dialog open={!!confirm} onClose={() => setConfirm(null)}
        title={confirm?.action === 'end' ? 'End this room?' : 'Delete this room?'}
        footer={<>
          <Button variant="secondary" onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="danger-solid" onClick={act}>{confirm?.action === 'end' ? 'End room' : 'Delete'}</Button>
        </>}>
        {confirm?.action === 'end'
          ? 'Everyone in the room is disconnected and the invite link stops working. You can still review the final code.'
          : 'The room and its code are deleted permanently.'}
      </Dialog>
    </>
  )
}
