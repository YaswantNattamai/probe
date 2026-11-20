import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import {
  IconArrowRight, IconCheck, IconHeadphones, IconMessage, IconMic, IconMicOff, IconPause, IconPlay, IconSend, IconStop, IconWifiOff,
} from '../icons'
import { api } from '../lib/api'
import { AudioPlayer, MicCapture } from '../lib/audio'
import { useAuth } from '../lib/auth'
import { InterviewSocket, type ServerEvent } from '../lib/interviewSocket'
import { INTERVIEW_TYPES, type SessionDetail } from '../lib/types'
import { Alert, Avatar, Badge, Button, Card, Dialog, PageLoader, TextArea, useTitle } from '../ui'
import { TYPE_ICON } from './Interviews'

interface Line {
  speaker: 'interviewer' | 'candidate'
  text: string
  utteranceId?: string
}

const fmt = (s: number) => `${Math.floor(Math.max(0, s) / 60)}:${String(Math.max(0, s) % 60).padStart(2, '0')}`
const PERSONA: Record<string, string> = { friendly: 'Friendly interviewer', strict: 'Senior engineer', hr: 'HR interviewer' }

function TypingDots() {
  return (
    <span className="inline-flex items-center gap-1" aria-label="Interviewer is thinking">
      {[0, 1, 2].map((i) => <span key={i} className="typing-dot h-1.5 w-1.5 rounded-full bg-slate-400 dark:bg-slate-500" />)}
    </span>
  )
}

function SpeakingBars() {
  return (
    <span className="inline-flex h-3.5 items-end gap-0.5" aria-label="Speaking">
      {[0, 1, 2, 3].map((i) => <span key={i} className="eq-bar h-full w-0.5 rounded-full bg-indigo-500 dark:bg-indigo-400" />)}
    </span>
  )
}

function Message({ line, you, speaking }: { line: Line; you: string; speaking: boolean }) {
  const ai = line.speaker === 'interviewer'
  const interrupted = line.text.endsWith('(interrupted)')
  const text = interrupted ? line.text.slice(0, -'(interrupted)'.length).trim() : line.text
  return (
    <div className={`flex gap-3 ${ai ? '' : 'flex-row-reverse'}`}>
      <Avatar name={ai ? 'Probe' : you} kind={ai ? 'ai' : 'user'} size={32} />
      <div className={`flex max-w-[80%] flex-col ${ai ? 'items-start' : 'items-end'}`}>
        <span className="mb-1 flex items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
          {ai ? 'Interviewer' : 'You'}
          {speaking && <SpeakingBars />}
        </span>
        <p className={`whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-[15px] leading-relaxed ${ai
          ? 'rounded-tl-sm bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-100'
          : 'rounded-tr-sm bg-indigo-600 text-white'}`}>
          {text}
        </p>
        {interrupted && <span className="mt-1 text-xs text-slate-400 dark:text-slate-500">Interrupted</span>}
      </div>
    </div>
  )
}

export default function Interview() {
  const { id = '' } = useParams()
  const [params] = useSearchParams()
  const { user } = useAuth()
  const wantVoice = params.get('mode') === 'voice'
  const socket = useRef<InterviewSocket | null>(null)
  const player = useRef<AudioPlayer | null>(null)
  const mic = useRef<MicCapture | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const [session, setSession] = useState<SessionDetail | null>(null)
  const [sessionChecked, setSessionChecked] = useState(false) // connect only once we know it isn't finished
  const [lines, setLines] = useState<Line[]>([])
  const [conn, setConn] = useState('connecting')
  const [mode, setMode] = useState<'text' | 'voice'>(wantVoice ? 'voice' : 'text')
  const [voiceReady, setVoiceReady] = useState(!wantVoice) // voice needs a click to start audio
  const [micOn, setMicOn] = useState(false)
  const [partial, setPartial] = useState('')
  const [speakingId, setSpeakingId] = useState<string | null>(null)
  const [thinking, setThinking] = useState(false)
  const [paused, setPaused] = useState(false)
  const [ended, setEnded] = useState<string | null>(null)
  const [remaining, setRemaining] = useState<number | null>(null)
  const [duration, setDuration] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [takenOver, setTakenOver] = useState(false)
  const [draft, setDraft] = useState('')
  const [confirmEnd, setConfirmEnd] = useState(false)
  useTitle(ended ? 'Interview finished' : 'Interview')

  useEffect(() => {
    api<SessionDetail>('GET', `/sessions/${id}`)
      .then((s) => {
        setSession(s)
        if (s.status === 'ended') setEnded('ended') // reopened after finishing: show the summary
      })
      .catch(() => {})
      .finally(() => setSessionChecked(true))
  }, [id])

  useEffect(() => {
    if (!voiceReady || !sessionChecked || session?.status === 'ended') return
    const onEvent = (e: ServerEvent) => {
      switch (e.type) {
        case 'session.ready':
          setLines((e.transcript as Line[]).map(({ speaker, text }) => ({ speaker, text })))
          setRemaining(e.remaining_s as number)
          setDuration(e.duration_s as number)
          setPaused(e.status === 'paused')
          if (e.status === 'ended') setEnded('ended')
          break
        case 'interviewer.thinking':
          setThinking(true)
          break
        case 'interviewer.speaking.start':
          if (e.sample_rate) {
            player.current?.begin(e.utterance_id as string, e.sample_rate as number)
            setSpeakingId(e.utterance_id as string)
          }
          break
        case 'interviewer.text': {
          setThinking(false)
          const uid = e.utterance_id as string
          // Captions stream sentence by sentence: append to this utterance's bubble.
          setLines((l) => {
            const last = l[l.length - 1]
            if (last?.utteranceId === uid) {
              return [...l.slice(0, -1), { ...last, text: `${last.text} ${e.text as string}` }]
            }
            return [...l, { speaker: 'interviewer', text: e.text as string, utteranceId: uid }]
          })
          break
        }
        case 'interviewer.speaking.end':
          if (player.current) player.current.end(e.utterance_id as string)
          else setSpeakingId(null)
          break
        case 'interviewer.interrupted': {
          // Barge-in: stop playback now; the caption keeps only what was actually heard.
          player.current?.flush()
          setSpeakingId(null)
          const uid = e.utterance_id as string
          const heard = (e.heard as string) || '…'
          setLines((l) => l.map((x) => (x.utteranceId === uid ? { ...x, text: `${heard} (interrupted)` } : x)))
          break
        }
        case 'transcript.partial':
          setPartial(e.text as string)
          break
        case 'transcript.final':
          setPartial('')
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
        case 'session.mode':
          setMode(e.mode as 'text' | 'voice')
          if (e.mode === 'text') {
            mic.current?.stop()
            setMicOn(false)
            setNotice('Voice is unavailable right now, so the interview switched to text. Type your answers below.')
          }
          break
        case 'session.ended':
          setThinking(false)
          setEnded(e.reason as string)
          mic.current?.stop()
          setMicOn(false)
          break
        case 'error':
          if (e.code === 'session_not_open') break // already finished; the session fetch shows the summary
          if (e.code === 'session_taken_over') {
            setTakenOver(true)
            mic.current?.stop()
            setMicOn(false)
            player.current?.flush()
            setSpeakingId(null)
            setThinking(false)
          }
          setError(e.message as string)
          break
      }
    }
    const s = new InterviewSocket(
      id,
      { onEvent, onConnection: setConn, onAudio: (f) => player.current?.push(f) },
      wantVoice ? 'voice' : 'text',
    )
    socket.current = s
    if (wantVoice) {
      player.current = new AudioPlayer((uid) => {
        setSpeakingId(null)
        s.playbackFinished(uid)
      })
    }
    s.connect().catch((e) => setError(e.message))
    return () => {
      s.close()
      mic.current?.stop()
      player.current?.close()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- connect once per session, not on every detail refresh
  }, [id, voiceReady, wantVoice, sessionChecked, session?.status])

  useEffect(() => {
    // Scroll the conversation panel only (not the whole page) as new lines arrive.
    const el = scroller.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [lines, thinking, partial])

  async function toggleMic() {
    if (micOn) {
      mic.current?.stop()
      setMicOn(false)
      return
    }
    try {
      await player.current?.unlock()
      mic.current = new MicCapture()
      await mic.current.start((pcm) => socket.current?.sendAudio(pcm))
      setMicOn(true)
      setError(null)
    } catch (e) {
      setError(`We couldn't access your microphone. Allow microphone access in your browser and try again. (${(e as Error).message})`)
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!draft.trim()) return
    socket.current?.answer(draft.trim())
    setDraft('')
  }

  async function continueHere() {
    setTakenOver(false)
    setError(null)
    try {
      await socket.current?.reconnectNow()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const TypeIcon = TYPE_ICON[session?.interview_type ?? ''] ?? IconMessage
  const title = session ? INTERVIEW_TYPES[session.interview_type] : 'Interview'
  const you = user?.email ?? 'You'

  if (!voiceReady) {
    return (
      <div className="mx-auto max-w-lg py-6">
        <Card className="space-y-6 p-8 text-center">
          <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
            <IconMic size={26} />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight">Ready when you are</h1>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">{title}{session ? ` · ${session.duration_s / 60} min` : ''}</p>
          </div>
          <ul className="space-y-3 text-left text-sm text-slate-600 dark:text-slate-400">
            <li className="flex gap-3"><IconHeadphones size={18} className="shrink-0 text-indigo-600 dark:text-indigo-400" />Use headphones so the interviewer doesn't hear itself.</li>
            <li className="flex gap-3"><IconMic size={18} className="shrink-0 text-indigo-600 dark:text-indigo-400" />Your browser will ask for microphone access. Allow it.</li>
            <li className="flex gap-3"><IconPause size={18} className="shrink-0 text-indigo-600 dark:text-indigo-400" />Pause briefly when you finish an answer. Talk over the interviewer to interrupt it.</li>
          </ul>
          <Button size="lg" className="w-full" onClick={() => setVoiceReady(true)}>Start interview</Button>
          <Link to="/interviews" className="block text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white">Not now</Link>
        </Card>
      </div>
    )
  }

  if (ended) {
    return (
      <div className="mx-auto max-w-lg py-6">
        <Card className="space-y-6 p-8 text-center">
          <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-emerald-50 text-emerald-600 dark:bg-emerald-950 dark:text-emerald-400">
            <IconCheck size={28} />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight">{ended === 'time_up' ? "Time's up. Nice work!" : 'Interview complete'}</h1>
            <p className="mt-2 text-sm text-slate-500 dark:text-slate-400">
              Your feedback report is ready about a minute after the interview ends: scores with quotes from your
              answers, delivery metrics, and stronger versions of your weakest answers to practise. If you have a
              prep plan, your coach updates it from this report.
            </p>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:justify-center">
            <Link to={`/interviews/${id}/report`}><Button size="lg" className="w-full">View feedback report <IconArrowRight size={18} /></Button></Link>
            <Link to="/plan"><Button size="lg" variant="secondary" className="w-full">Back to your prep plan</Button></Link>
          </div>
        </Card>
      </div>
    )
  }

  if (conn === 'connecting' && lines.length === 0 && !error) return <PageLoader label="Connecting to your interviewer…" />

  const connected = conn === 'open'
  const canType = connected && !thinking && !paused
  const progress = duration && remaining !== null ? Math.min(100, Math.max(0, ((duration - remaining) / duration) * 100)) : 0
  const status = conn === 'reconnecting'
    ? <Badge tone="amber" dot>Reconnecting</Badge>
    : !connected ? <Badge tone="red" dot>Offline</Badge>
    : paused ? <Badge tone="amber">Paused</Badge>
    : <Badge tone="red" dot>Live</Badge>

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-4" style={{ minHeight: 'calc(100vh - 12rem)' }}>
      {/* Session bar */}
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-4">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
            <TypeIcon size={18} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h1 className="truncate font-semibold">{title}</h1>
              {status}
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {session ? `${PERSONA[session.persona] ?? session.persona} · ${session.difficulty[0].toUpperCase()}${session.difficulty.slice(1)} · ${session.topics.length} ${session.topics.length === 1 ? "topic" : "topics"}` : ' '}
            </p>
          </div>
          {remaining !== null && (
            <div className="text-right">
              <div className="font-mono text-2xl font-semibold tabular-nums tracking-tight">{fmt(remaining)}</div>
              <div className="text-xs text-slate-500 dark:text-slate-400">remaining</div>
            </div>
          )}
        </div>
        <div className="mt-4 h-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" role="progressbar"
          aria-label="Time used" aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full rounded-full bg-indigo-600 transition-[width] duration-1000 dark:bg-indigo-400" style={{ width: `${progress}%` }} />
        </div>
      </Card>

      {conn === 'closed' && (
        <Alert tone="warning" title={takenOver ? 'This interview is open in another tab or window' : "You're disconnected"}
          action={<Button size="sm" onClick={continueHere}>Continue here</Button>}>
          Your answers so far are saved and the clock is paused.
        </Alert>
      )}
      {notice && <Alert tone="info">{notice}</Alert>}
      {error && conn !== 'closed' && <Alert tone="error">{error}</Alert>}

      {/* Conversation */}
      <Card className="flex flex-1 flex-col p-0">
        <div ref={scroller} className="h-[52vh] flex-1 space-y-6 overflow-y-auto p-6" aria-live="polite">
          {lines.length === 0 && !thinking && (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-slate-500 dark:text-slate-400">
              <TypingDots />
              Your interviewer is getting ready…
            </div>
          )}
          {lines.map((l, i) => (
            <Message key={i} line={l} you={you} speaking={!!speakingId && l.utteranceId === speakingId} />
          ))}
          {partial && (
            <div className="flex flex-row-reverse gap-3">
              <Avatar name={you} size={32} />
              <div className="flex max-w-[80%] flex-col items-end">
                <span className="mb-1 flex items-center gap-1.5 text-xs font-medium text-red-600 dark:text-red-400">
                  <span className="h-1.5 w-1.5 rounded-full bg-red-500" aria-hidden="true" />Listening
                </span>
                <p className="rounded-2xl rounded-tr-sm border border-dashed border-indigo-300 bg-indigo-50 px-4 py-2.5 text-[15px] italic text-indigo-900 dark:border-indigo-800 dark:bg-indigo-950/60 dark:text-indigo-100">
                  {partial}
                </p>
              </div>
            </div>
          )}
          {thinking && (
            <div className="flex gap-3">
              <Avatar name="Probe" kind="ai" size={32} />
              <div className="rounded-2xl rounded-tl-sm bg-slate-100 px-4 py-3.5 dark:bg-slate-800"><TypingDots /></div>
            </div>
          )}
          {paused && (
            <div className="flex justify-center">
              <span className="rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-600/20 dark:bg-amber-950 dark:text-amber-300">
                Paused · the clock is stopped
              </span>
            </div>
          )}
        </div>

        {/* Controls */}
        <div className="border-t border-slate-100 p-4 dark:border-slate-800">
          {mode === 'voice' ? (
            <div className="flex items-center justify-between gap-4">
              <Button variant="ghost" onClick={() => (paused ? socket.current?.resume() : socket.current?.pause())} disabled={!connected}>
                {paused ? <><IconPlay size={16} />Resume</> : <><IconPause size={16} />Pause</>}
              </Button>
              <div className="flex flex-col items-center gap-2">
                <button onClick={toggleMic} disabled={!connected || paused}
                  aria-label={micOn ? 'Mute microphone' : 'Turn on microphone'} aria-pressed={micOn}
                  className={`flex h-16 w-16 items-center justify-center rounded-full text-white shadow-lg transition focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-indigo-300 disabled:opacity-40 ${micOn
                    ? 'mic-live bg-red-500 hover:bg-red-600' : 'bg-indigo-600 hover:bg-indigo-500'}`}>
                  {micOn ? <IconMic size={26} /> : <IconMicOff size={26} />}
                </button>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  {!micOn ? 'Tap to turn on your mic' : speakingId ? 'Interviewer speaking · talk to interrupt' : thinking ? 'Interviewer is thinking…' : 'Listening · pause when you finish'}
                </span>
              </div>
              <Button variant="danger" onClick={() => setConfirmEnd(true)} disabled={!connected}>
                <IconStop size={16} />End
              </Button>
            </div>
          ) : (
            <form onSubmit={submit} className="space-y-2">
              <div className="relative">
                <TextArea rows={3} value={draft} disabled={!canType} aria-label="Your answer"
                  placeholder={thinking ? 'The interviewer is thinking…' : paused ? 'Paused. Resume to answer.' : 'Type your answer…'}
                  className="pr-14" onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) submit(e) }} />
                <button type="submit" disabled={!canType || !draft.trim()} aria-label="Send answer"
                  className="absolute bottom-3 right-3 flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white transition hover:bg-indigo-500 disabled:opacity-40">
                  <IconSend size={16} />
                </button>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-slate-500 dark:text-slate-400">Enter to send · Shift+Enter for a new line</span>
                <div className="flex gap-2">
                  <Button size="sm" variant="ghost" onClick={() => (paused ? socket.current?.resume() : socket.current?.pause())} disabled={!connected}>
                    {paused ? <><IconPlay size={14} />Resume</> : <><IconPause size={14} />Pause</>}
                  </Button>
                  <Button size="sm" variant="danger" onClick={() => setConfirmEnd(true)} disabled={!connected}>
                    <IconStop size={14} />End interview
                  </Button>
                </div>
              </div>
            </form>
          )}
        </div>
      </Card>

      {conn === 'reconnecting' && (
        <p className="flex items-center justify-center gap-2 text-sm text-amber-700 dark:text-amber-400">
          <IconWifiOff size={16} /> Connection lost. Reconnecting… your answers are saved.
        </p>
      )}

      <Dialog open={confirmEnd} onClose={() => setConfirmEnd(false)} title="End the interview now?"
        footer={<>
          <Button variant="secondary" onClick={() => setConfirmEnd(false)}>Keep going</Button>
          <Button variant="danger-solid" onClick={() => { setConfirmEnd(false); socket.current?.end() }}>End interview</Button>
        </>}>
        You'll get feedback on the answers you've given so far.
        {remaining !== null && ` You still have ${fmt(remaining)} left.`}
      </Dialog>
    </div>
  )
}
