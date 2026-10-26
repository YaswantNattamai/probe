import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { InterviewSocket, type ServerEvent } from '../lib/interviewSocket'
import { Button, Card, ErrorText, TextArea } from '../ui'

interface Line {
  speaker: 'interviewer' | 'candidate'
  text: string
}

const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.max(0, s) % 60).padStart(2, '0')}`

export default function Interview() {
  const { id = '' } = useParams()
  const socket = useRef<InterviewSocket | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const [lines, setLines] = useState<Line[]>([])
  const [conn, setConn] = useState('connecting')
  const [thinking, setThinking] = useState(false)
  const [paused, setPaused] = useState(false)
  const [ended, setEnded] = useState<string | null>(null)
  const [remaining, setRemaining] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState('')

  useEffect(() => {
    const onEvent = (e: ServerEvent) => {
      switch (e.type) {
        case 'session.ready':
          setLines((e.transcript as Line[]).map(({ speaker, text }) => ({ speaker, text })))
          setRemaining(e.remaining_s as number)
          setPaused(e.status === 'paused')
          break
        case 'interviewer.thinking':
          setThinking(true)
          break
        case 'interviewer.text':
          setThinking(false)
          setLines((l) => [...l, { speaker: 'interviewer', text: e.text as string }])
          break
        case 'transcript.final':
          setLines((l) => [...l, { speaker: 'candidate', text: e.text as string }])
          break
        case 'session.timer':
          setRemaining(e.remaining_s as number)
          break
        case 'session.paused':
          setPaused(true)
          setThinking(false)
          break
        case 'session.resumed':
          setPaused(false)
          setError(null)
          break
        case 'session.ended':
          setThinking(false)
          setEnded(e.reason as string)
          break
        case 'error':
          setError(e.message as string)
          break
      }
    }
    const s = new InterviewSocket(id, { onEvent, onConnection: setConn })
    socket.current = s
    s.connect().catch((e) => setError(e.message))
    return () => s.close()
  }, [id])

  useEffect(() => bottom.current?.scrollIntoView({ behavior: 'smooth' }), [lines, thinking])

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!draft.trim()) return
    socket.current?.answer(draft.trim())
    setDraft('')
  }

  const canAnswer = conn === 'open' && !thinking && !paused && !ended

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="text-sm text-slate-600">
          {conn === 'reconnecting' ? 'Reconnecting…' : conn === 'closed' && !ended ? 'Disconnected' : ''}
        </div>
        <div className="flex items-center gap-3">
          {remaining !== null && !ended && <span className="font-mono text-lg">{fmt(remaining)}</span>}
          {!ended && (paused
            ? <Button variant="secondary" onClick={() => socket.current?.resume()}>Resume</Button>
            : <Button variant="secondary" onClick={() => socket.current?.pause()}>Pause</Button>)}
          {!ended && <Button variant="danger" onClick={() => socket.current?.end()}>End interview</Button>}
        </div>
      </div>

      <Card className="h-[55vh] space-y-3 overflow-y-auto">
        {lines.map((l, i) => (
          <div key={i} className={l.speaker === 'interviewer' ? 'mr-12' : 'ml-12 text-right'}>
            <div className={`inline-block rounded-xl px-4 py-2 text-sm ${
              l.speaker === 'interviewer' ? 'bg-slate-100' : 'bg-indigo-600 text-white'}`}>
              {l.text}
            </div>
          </div>
        ))}
        {thinking && <div className="text-sm italic text-slate-500">Interviewer is thinking…</div>}
        {paused && !ended && <div className="text-sm text-amber-700">Paused. The clock is stopped.</div>}
        <div ref={bottom} />
      </Card>

      <ErrorText error={error} />

      {ended ? (
        <Card>
          <p className="font-medium">
            Interview finished{ended === 'time_up' ? ' (time is up)' : ''}.
          </p>
          <Link className="text-sm font-medium text-indigo-700" to={`/interviews/${id}/report`}>
            See your feedback report →
          </Link>
        </Card>
      ) : (
        <form onSubmit={submit} className="flex gap-3">
          <TextArea rows={3} value={draft} disabled={!canAnswer} placeholder="Type your answer…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) submit(e) }} />
          <Button type="submit" disabled={!canAnswer || !draft.trim()}>Send</Button>
        </form>
      )}
    </div>
  )
}
