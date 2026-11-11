import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { AudioPlayer, MicCapture } from '../lib/audio'
import { InterviewSocket, type ServerEvent } from '../lib/interviewSocket'
import { Button, Card, ErrorText, TextArea } from '../ui'

interface Line {
  speaker: 'interviewer' | 'candidate'
  text: string
  utteranceId?: string
}

const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.max(0, s) % 60).padStart(2, '0')}`

export default function Interview() {
  const { id = '' } = useParams()
  const [params] = useSearchParams()
  const wantVoice = params.get('mode') === 'voice'
  const socket = useRef<InterviewSocket | null>(null)
  const player = useRef<AudioPlayer | null>(null)
  const mic = useRef<MicCapture | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const [lines, setLines] = useState<Line[]>([])
  const [conn, setConn] = useState('connecting')
  const [mode, setMode] = useState<'text' | 'voice'>(wantVoice ? 'voice' : 'text')
  const [voiceReady, setVoiceReady] = useState(!wantVoice) // voice needs a click to start audio
  const [micOn, setMicOn] = useState(false)
  const [partial, setPartial] = useState('')
  const [speaking, setSpeaking] = useState(false)
  const [thinking, setThinking] = useState(false)
  const [paused, setPaused] = useState(false)
  const [ended, setEnded] = useState<string | null>(null)
  const [remaining, setRemaining] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [takenOver, setTakenOver] = useState(false)
  const [draft, setDraft] = useState('')

  useEffect(() => {
    if (!voiceReady) return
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
        case 'interviewer.speaking.start':
          if (e.sample_rate) {
            player.current?.begin(e.utterance_id as string, e.sample_rate as number)
            setSpeaking(true)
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
          else setSpeaking(false)
          break
        case 'interviewer.interrupted': {
          // Barge-in: stop playback now; the caption keeps only what was actually heard.
          player.current?.flush()
          setSpeaking(false)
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
          }
          break
        case 'session.ended':
          setThinking(false)
          setEnded(e.reason as string)
          mic.current?.stop()
          setMicOn(false)
          break
        case 'error':
          if (e.code === 'session_taken_over') {
            setTakenOver(true)
            mic.current?.stop()
            setMicOn(false)
            player.current?.flush()
            setSpeaking(false)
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
        setSpeaking(false)
        s.playbackFinished(uid)
      })
    }
    s.connect().catch((e) => setError(e.message))
    return () => {
      s.close()
      mic.current?.stop()
      player.current?.close()
    }
  }, [id, voiceReady, wantVoice])

  useEffect(() => {
    // Braces matter: scrollIntoView returns a Promise in newer browsers, and an effect must
    // return nothing or a cleanup function, otherwise React crashes on the next update.
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [lines, thinking, partial])

  async function startVoice() {
    // A click is required before browsers allow audio playback and mic capture.
    setVoiceReady(true)
  }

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
    } catch (e) {
      setError(`Microphone unavailable: ${(e as Error).message}`)
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!draft.trim()) return
    socket.current?.answer(draft.trim())
    setDraft('')
  }

  if (!voiceReady) {
    return (
      <Card className="mx-auto max-w-md space-y-3 text-center">
        <p className="font-medium">Voice interview</p>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Use headphones if you can. Speak naturally; the interviewer replies once you pause.
        </p>
        <Button onClick={startVoice}>Start</Button>
      </Card>
    )
  }

  const canType = conn === 'open' && !thinking && !paused && !ended
  const connected = conn === 'open'

  async function continueHere() {
    setTakenOver(false)
    setError(null)
    try {
      await socket.current?.reconnectNow()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="text-sm text-slate-600 dark:text-slate-400">
          {conn === 'reconnecting' ? 'Reconnecting…' : conn === 'closed' && !ended ? 'Disconnected' : ''}
        </div>
        <div className="flex items-center gap-3">
          {remaining !== null && !ended && <span className="font-mono text-lg">{fmt(remaining)}</span>}
          {mode === 'voice' && !ended && (
            <Button variant={micOn ? 'danger' : 'primary'} onClick={toggleMic} disabled={!connected}>
              {micOn ? 'Mute mic' : 'Start microphone'}
            </Button>
          )}
          {!ended && (paused
            ? <Button variant="secondary" onClick={() => socket.current?.resume()} disabled={!connected}>Resume</Button>
            : <Button variant="secondary" onClick={() => socket.current?.pause()} disabled={!connected}>Pause</Button>)}
          {!ended && <Button variant="danger" onClick={() => socket.current?.end()} disabled={!connected}>End interview</Button>}
        </div>
      </div>

      <Card className="h-[55vh] space-y-3 overflow-y-auto">
        {lines.map((l, i) => (
          <div key={i} className={l.speaker === 'interviewer' ? 'mr-12' : 'ml-12 text-right'}>
            <div className={`inline-block rounded-xl px-4 py-2 text-sm ${
              l.speaker === 'interviewer' ? 'bg-slate-100 dark:bg-slate-800' : 'bg-indigo-600 text-white'}`}>
              {l.text}
            </div>
          </div>
        ))}
        {partial && (
          <div className="ml-12 text-right">
            <div className="inline-block rounded-xl bg-indigo-100 dark:bg-indigo-900 px-4 py-2 text-sm italic text-indigo-900 dark:text-indigo-100">{partial}</div>
          </div>
        )}
        {thinking && <div className="text-sm italic text-slate-500 dark:text-slate-400">Interviewer is thinking…</div>}
        {speaking && <div className="text-sm text-indigo-700 dark:text-indigo-300">Interviewer is speaking…</div>}
        {paused && !ended && <div className="text-sm text-amber-700 dark:text-amber-400">Paused. The clock is stopped.</div>}
        <div ref={bottom} />
      </Card>

      {conn === 'closed' && !ended ? (
        <Card className="space-y-3 border-amber-200 dark:border-amber-900">
          <p className="font-medium">
            {takenOver ? 'This interview was opened in another tab or window.' : 'You are disconnected from this interview.'}
          </p>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Your answers so far are saved and the clock is paused. Continue here to pick up where you left off.
          </p>
          <Button onClick={continueHere}>Continue here</Button>
        </Card>
      ) : (
        <ErrorText error={error} />
      )}

      {ended ? (
        <Card>
          <p className="font-medium">Interview finished{ended === 'time_up' ? ' (time is up)' : ''}.</p>
          <Link className="text-sm font-medium text-indigo-700 dark:text-indigo-300" to={`/interviews/${id}/report`}>
            See your feedback report →
          </Link>
        </Card>
      ) : mode === 'voice' ? (
        <p className="text-center text-sm text-slate-500 dark:text-slate-400">
          {micOn ? 'Listening. Pause for a moment when you have finished your answer.' : 'Turn on the microphone to answer.'}
        </p>
      ) : (
        <form onSubmit={submit} className="flex gap-3">
          <TextArea rows={3} value={draft} disabled={!canType} placeholder="Type your answer…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) submit(e) }} />
          <Button type="submit" disabled={!canType || !draft.trim()}>Send</Button>
        </form>
      )}
    </div>
  )
}
