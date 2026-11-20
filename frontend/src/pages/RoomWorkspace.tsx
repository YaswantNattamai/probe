import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { MonacoBinding } from '../lib/yMonaco'
import type * as Y from 'yjs'
import {
  IconArrowLeft, IconCheck, IconClock, IconCode, IconCopy, IconDownload, IconFile, IconPause, IconPlay, IconStop, IconUsers, IconX,
} from '../icons'
import { api, ApiError } from '../lib/api'
import { docFromArchive, PEER_COLORS, RoomClient, safeColor, safeName, type Peer, type RoomStatus } from '../lib/collab'
import { followAppTheme, monaco } from '../lib/monaco'
import { forgetRoomToken, inviteUrl, roomToken, type Identity } from '../lib/rooms'
import { CodeRunner, type RunLanguage } from '../lib/runner'
import { ThemeToggle } from '../lib/theme'
import type { RoomOut } from '../lib/types'
import { Alert, Badge, Button, Dialog, EmptyState, LogoMark, PageLoader, Spinner, useTitle, useToast } from '../ui'

// --- languages ---------------------------------------------------------------------------------

const LANGUAGES: { id: string; label: string; runnable: boolean; ext: string }[] = [
  { id: 'python', label: 'Python', runnable: true, ext: 'py' },
  { id: 'javascript', label: 'JavaScript', runnable: true, ext: 'js' },
  { id: 'typescript', label: 'TypeScript', runnable: false, ext: 'ts' },
  { id: 'java', label: 'Java', runnable: false, ext: 'java' },
  { id: 'cpp', label: 'C++', runnable: false, ext: 'cpp' },
  { id: 'go', label: 'Go', runnable: false, ext: 'go' },
]
const STARTERS: Record<string, string> = {
  python: '# Write your solution here\n\ndef solve(nums):\n    pass\n\n\nprint(solve([2, 7, 11, 15]))\n',
  javascript: '// Write your solution here\n\nfunction solve(nums) {\n  \n}\n\nconsole.log(solve([2, 7, 11, 15]))\n',
  typescript: '// Write your solution here\n\nfunction solve(nums: number[]): number {\n  return 0\n}\n',
  java: 'class Solution {\n    public static void main(String[] args) {\n        // Write your solution here\n    }\n}\n',
  cpp: '#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    // Write your solution here\n    return 0;\n}\n',
  go: 'package main\n\nimport "fmt"\n\nfunc main() {\n\t// Write your solution here\n\tfmt.Println()\n}\n',
}
const PROBLEM_TEMPLATE =
  '# Problem\n\nWrite or paste the question here. Everyone in the room can edit this pane.\n\n' +
  '## Example\n\nInput:  nums = [2, 7, 11, 15], target = 9\nOutput: [0, 1]\n\n## Constraints\n\n- 2 <= nums.length <= 10^4\n'

const EDITOR_FONT = "'JetBrains Mono', 'Cascadia Code', Consolas, 'SF Mono', monospace"

// --- small hooks -------------------------------------------------------------------------------

/** Re-render whenever a Yjs map changes; returns its current plain value. */
function useYMap<T extends object>(map: Y.Map<unknown> | null): T {
  const [value, setValue] = useState<T>(() => (map ? (map.toJSON() as T) : ({} as T)))
  useEffect(() => {
    if (!map) return
    const update = () => setValue(map.toJSON() as T)
    update()
    map.observe(update)
    return () => map.unobserve(update)
  }, [map])
  return value
}

function usePeers(client: RoomClient | null): Peer[] {
  const [peers, setPeers] = useState<Peer[]>([])
  useEffect(() => {
    if (!client) return
    const update = () => setPeers(client.peers())
    update()
    client.awareness.on('change', update)
    return () => client.awareness.off('change', update)
  }, [client])
  return peers
}

/** Remote cursors and selections in each peer's colour, with a name tag on the caret. */
function PeerStyles({ peers }: { peers: Peer[] }) {
  const css = peers
    .filter((p) => !p.isMe && Number.isInteger(p.clientId))
    .map((p) => {
      const c = safeColor(p.color)
      const label = JSON.stringify(safeName(p.name))
      return `.yRemoteSelection-${p.clientId}{background-color:${c}33}
.yRemoteSelectionHead-${p.clientId}{position:absolute;border-left:2px solid ${c};height:100%;box-sizing:border-box}
.yRemoteSelectionHead-${p.clientId}::after{content:${label};position:absolute;left:-2px;top:-1.35em;background:${c};color:#fff;font:600 10.5px/1.5 ui-sans-serif,system-ui,sans-serif;padding:0 6px;border-radius:4px 4px 4px 0;white-space:nowrap;pointer-events:none;z-index:10}`
    })
    .join('\n')
  return <style>{css}</style>
}

// --- editor ------------------------------------------------------------------------------------

function CollabEditor({ text, client, language, readOnly, minimal, onRun, label }: {
  text: Y.Text
  client: RoomClient | null
  language: string
  readOnly?: boolean
  minimal?: boolean
  onRun?: () => void
  label: string
}) {
  const host = useRef<HTMLDivElement>(null)
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null)
  const runRef = useRef(onRun)
  runRef.current = onRun

  useEffect(() => {
    if (!host.current) return
    const model = monaco.editor.createModel('', language)
    // The shared text uses LF line endings. Monaco defaults to the OS line ending (CRLF on
    // Windows), which shifts every offset by one per line, so the binding would apply edits
    // in the wrong place.
    model.setEOL(monaco.editor.EndOfLineSequence.LF)
    const editor = monaco.editor.create(host.current, {
      model,
      readOnly,
      automaticLayout: true,
      // Prose (the problem) reads better in the UI font; code stays monospace.
      fontFamily: minimal ? "ui-sans-serif, 'Segoe UI Variable Text', 'Segoe UI', system-ui, sans-serif" : EDITOR_FONT,
      fontSize: 14,
      lineHeight: minimal ? 22 : 21,
      fontLigatures: !minimal,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      padding: { top: 18, bottom: 18 },
      lineNumbers: minimal ? 'off' : 'on',
      glyphMargin: false,
      folding: !minimal,
      wordWrap: minimal ? 'on' : 'off',
      renderLineHighlight: minimal ? 'none' : 'all',
      cursorBlinking: 'smooth',
      cursorSmoothCaretAnimation: 'on',
      smoothScrolling: true,
      tabSize: language === 'python' || language === 'java' || language === 'cpp' ? 4 : 2,
      scrollbar: { verticalScrollbarSize: 10, horizontalScrollbarSize: 10 },
      overviewRulerLanes: 0,
      ariaLabel: label,
      bracketPairColorization: { enabled: true },
    })
    editorRef.current = editor
    const binding = new MonacoBinding(text, model, new Set([editor]), client?.awareness ?? null)
    if (import.meta.env.DEV) {
      // Test hook (development builds only): compare the shared text with what the editor shows.
      const w = window as unknown as { __probeEditors?: Record<string, { y: () => string; model: () => string }> }
      w.__probeEditors = { ...w.__probeEditors, [label]: { y: () => text.toString(), model: () => model.getValue() } }
    }
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runRef.current?.())
    return () => {
      binding.destroy()
      editor.dispose()
      model.dispose()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one editor per text/connection
  }, [text, client, readOnly, minimal])

  useEffect(() => {
    const model = editorRef.current?.getModel()
    if (model) monaco.editor.setModelLanguage(model, language)
  }, [language])

  return <div ref={host} className="h-full w-full" />
}

// --- top bar pieces ----------------------------------------------------------------------------

function Participants({ peers }: { peers: Peer[] }) {
  const shown = peers.slice(0, 5)
  return (
    <div className="flex items-center" aria-label={`${peers.length} in the room`}>
      <div className="flex -space-x-2">
        {shown.map((p) => (
          <span key={p.clientId} title={`${p.name}${p.isMe ? ' (you)' : ''}${p.role === 'host' ? ' · host' : ''}`}
            style={{ backgroundColor: p.color }}
            className="relative inline-flex h-8 w-8 items-center justify-center rounded-full text-xs font-semibold text-white ring-2 ring-white dark:ring-slate-950">
            {p.name.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase()}
            <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-emerald-500 ring-2 ring-white dark:ring-slate-950" />
          </span>
        ))}
      </div>
      {peers.length > shown.length && <span className="ml-2 text-xs text-slate-500">+{peers.length - shown.length}</span>}
    </div>
  )
}

interface TimerState { running?: boolean; endsAt?: number; remainingMs?: number; durationMs?: number }
const fmtClock = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

function SharedTimer({ map, readOnly }: { map: Y.Map<unknown>; readOnly: boolean }) {
  const t = useYMap<TimerState>(map)
  const [, tick] = useState(0)
  useEffect(() => {
    if (!t.running) return
    const id = window.setInterval(() => tick((n) => n + 1), 250)
    return () => window.clearInterval(id)
  }, [t.running])
  const duration = t.durationMs ?? 45 * 60_000
  const remaining = t.running && t.endsAt ? t.endsAt - Date.now() : (t.remainingMs ?? duration)
  const over = remaining <= 0 && t.running

  const set = (patch: TimerState) => map.doc?.transact(() => Object.entries(patch).forEach(([k, v]) => map.set(k, v)))
  return (
    <div className={`flex items-center gap-1 rounded-lg px-1.5 py-1 ring-1 ring-inset ${over
      ? 'bg-red-50 ring-red-200 dark:bg-red-950/50 dark:ring-red-900' : 'bg-slate-50 ring-slate-200 dark:bg-slate-900 dark:ring-slate-800'}`}>
      <IconClock size={14} className={`ml-1 ${over ? 'text-red-600' : 'text-slate-400'}`} />
      <span className={`w-14 text-center font-mono text-sm font-semibold tabular-nums ${over ? 'text-red-600 dark:text-red-400' : ''}`}
        aria-label="Shared timer">{over ? "Time's up" : fmtClock(remaining)}</span>
      {!readOnly && (
        <>
          {t.running ? (
            <button className="rounded p-1 text-slate-500 hover:bg-slate-200 dark:hover:bg-slate-800" aria-label="Pause timer"
              onClick={() => set({ running: false, remainingMs: Math.max(0, (t.endsAt ?? 0) - Date.now()) })}><IconPause size={14} /></button>
          ) : (
            <button className="rounded p-1 text-slate-500 hover:bg-slate-200 dark:hover:bg-slate-800" aria-label="Start timer"
              onClick={() => set({ running: true, endsAt: Date.now() + (t.remainingMs ?? duration), durationMs: duration })}><IconPlay size={14} /></button>
          )}
          <select aria-label="Timer length" value={duration / 60_000}
            className="rounded bg-transparent px-1 text-xs text-slate-500 focus:outline-none"
            onChange={(e) => { const d = Number(e.target.value) * 60_000; set({ running: false, durationMs: d, remainingMs: d, endsAt: 0 }) }}>
            {[15, 30, 45, 60].map((m) => <option key={m} value={m}>{m}m</option>)}
          </select>
        </>
      )}
    </div>
  )
}

const STATUS_BADGE: Record<RoomStatus, { label: string; tone: 'green' | 'amber' | 'red' | 'neutral' }> = {
  connecting: { label: 'Connecting', tone: 'neutral' },
  syncing: { label: 'Syncing', tone: 'neutral' },
  live: { label: 'Live', tone: 'green' },
  reconnecting: { label: 'Reconnecting', tone: 'amber' },
  ended: { label: 'Ended', tone: 'neutral' },
  failed: { label: 'Offline', tone: 'red' },
}

// --- output ------------------------------------------------------------------------------------

interface RunState { status?: 'running' | 'done'; by?: string; language?: string; output?: string; ok?: boolean; ms?: number; at?: number; note?: string }

function OutputPanel({ run, open, onToggle }: { run: RunState; open: boolean; onToggle: () => void }) {
  return (
    <section className="flex min-h-0 flex-col border-t border-slate-200 bg-slate-50/80 dark:border-slate-800 dark:bg-slate-950" style={{ height: open ? 210 : 38 }}>
      <button onClick={onToggle} aria-expanded={open}
        className="flex h-[38px] shrink-0 items-center gap-2 px-4 text-xs font-medium text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white">
        <span className="uppercase tracking-wide">Output</span>
        {run.status === 'running' && <span className="flex items-center gap-1.5 font-normal"><Spinner size={12} />{run.note ?? 'Running'}{run.by ? ` · ${safeName(run.by)}` : ''}</span>}
        {run.status === 'done' && (
          <span className="flex items-center gap-1.5 font-normal">
            {run.ok ? <IconCheck size={12} className="text-emerald-600" /> : <IconX size={12} className="text-red-600" />}
            {safeName(run.by)} ran {LANGUAGES.find((l) => l.id === run.language)?.label} · {run.ms} ms
          </span>
        )}
        <span className="ml-auto text-slate-400">{open ? 'Hide' : 'Show'}</span>
      </button>
      {open && (
        <pre aria-live="polite" className={`min-h-0 flex-1 overflow-auto whitespace-pre-wrap px-4 pb-3 font-mono text-[13px] leading-relaxed ${run.ok === false ? 'text-red-700 dark:text-red-300' : 'text-slate-800 dark:text-slate-200'}`}>
          {run.status ? (run.output || (run.status === 'done' ? '(no output)' : '')) : <span className="text-slate-400">Press Run or Ctrl+Enter. Output is shared with everyone in the room.</span>}
        </pre>
      )}
    </section>
  )
}

// --- page --------------------------------------------------------------------------------------

type Mode =
  | { kind: 'loading' }
  | { kind: 'live'; me: Identity }
  | { kind: 'review'; room: RoomOut; doc: Y.Doc }
  | { kind: 'ended' }
  | { kind: 'denied'; message: string }

export default function RoomWorkspace() {
  const { id = '' } = useParams()
  const toast = useToast()
  const [mode, setMode] = useState<Mode>({ kind: 'loading' })
  const [client, setClient] = useState<RoomClient | null>(null)
  const [status, setStatus] = useState<RoomStatus>('connecting')
  const [notice, setNotice] = useState<string | null>(null)
  const [room, setRoom] = useState<RoomOut | null>(null)
  const [split, setSplit] = useState(38) // problem pane width, %
  const [pane, setPane] = useState<'problem' | 'code'>('code') // small screens
  const [outputOpen, setOutputOpen] = useState(true)
  const [invite, setInvite] = useState(false)
  const [confirmEnd, setConfirmEnd] = useState(false)
  const runner = useMemo(() => new CodeRunner(), [])
  const initialised = useRef(false)

  // Who am I, and is the room open? (owner, guest with a token, or no access)
  useEffect(() => {
    let cancelled = false
    roomToken(id)
      .then((me) => !cancelled && setMode({ kind: 'live', me: { name: me.name, role: me.role, title: me.title } }))
      .catch(async (e) => {
        if (cancelled) return
        if (e instanceof ApiError && e.status === 410) {
          const review = await loadReview(id)
          if (!cancelled) setMode(review ?? { kind: 'ended' })
        } else {
          setMode({ kind: 'denied', message: 'Ask the host for the invite link to join this room.' })
        }
      })
    return () => { cancelled = true }
  }, [id])

  // The room ended while we were in it (or a cached token let us in after it ended): the owner
  // switches to the read-only review; guests get the goodbye screen.
  useEffect(() => {
    if (status !== 'ended' || mode.kind !== 'live') return
    forgetRoomToken(id)
    if (mode.me.role !== 'host') return
    let cancelled = false
    void loadReview(id).then((review) => { if (!cancelled && review) setMode(review) })
    return () => { cancelled = true }
  }, [status, mode, id])

  // The owner sees the title and invite controls.
  useEffect(() => {
    if (mode.kind === 'live' && mode.me.role === 'host') api<RoomOut>('GET', `/rooms/${id}`).then(setRoom).catch(() => {})
  }, [id, mode])

  // Connect.
  useEffect(() => {
    if (mode.kind !== 'live') return
    const c = new RoomClient(id, async () => (await roomToken(id)).token, (s, detail) => {
      setStatus(s)
      if (detail) setNotice(detail)
    })
    // Colour from the random Yjs client id: stable for this visit, different per person.
    c.awareness.setLocalStateField('user', {
      name: mode.me.name,
      role: mode.me.role,
      color: PEER_COLORS[c.doc.clientID % PEER_COLORS.length],
    })
    setClient(c)
    void c.connect()
    const leave = () => c.close()
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      c.close()
      setClient(null)
    }
  }, [id, mode])

  useEffect(() => () => runner.reset(), [runner])
  useEffect(() => followAppTheme(), [])

  const doc = mode.kind === 'review' ? mode.doc : client?.doc ?? null
  const meta = useMemo(() => doc?.getMap<unknown>('meta') ?? null, [doc])
  const runMap = useMemo(() => doc?.getMap<unknown>('run') ?? null, [doc])
  const timerMap = useMemo(() => doc?.getMap<unknown>('timer') ?? null, [doc])
  const code = useMemo(() => doc?.getText('code') ?? null, [doc])
  const problem = useMemo(() => doc?.getText('problem') ?? null, [doc])
  const metaValue = useYMap<{ language?: string; initialized?: boolean }>(meta)
  const run = useYMap<RunState>(runMap)
  const peers = usePeers(client)
  const language = metaValue.language ?? 'python'
  const lang = LANGUAGES.find((l) => l.id === language) ?? LANGUAGES[0]
  const readOnly = mode.kind === 'review'
  const isHost = mode.kind === 'live' && mode.me.role === 'host'
  const title = mode.kind === 'review' ? mode.room.title : room?.title ?? (mode.kind === 'live' ? mode.me.title : undefined) ?? 'Practice room'
  useTitle(title)

  // First time the host's room is live: seed the problem template and starter code once.
  useEffect(() => {
    if (status !== 'live' || !isHost || initialised.current || !doc || !meta || !code || !problem || !room) return
    initialised.current = true
    if (meta.get('initialized')) return
    doc.transact(() => {
      if (problem.length === 0) problem.insert(0, room.seed_problem || PROBLEM_TEMPLATE)
      if (code.length === 0) code.insert(0, STARTERS.python)
      meta.set('language', 'python')
      meta.set('initialized', true)
    })
  }, [status, isHost, doc, meta, code, problem, room])

  function changeLanguage(next: string) {
    if (!doc || !meta || !code) return
    doc.transact(() => {
      // Swap the starter only if nobody has written anything yet.
      if (code.toString() === STARTERS[language]) {
        code.delete(0, code.length)
        code.insert(0, STARTERS[next] ?? '')
      }
      meta.set('language', next)
    })
  }

  const runCode = useCallback(async () => {
    if (!runMap || !code || !lang.runnable || run.status === 'running' || readOnly) return
    const me = mode.kind === 'live' ? mode.me.name : 'You'
    const set = (patch: RunState) => runMap.doc?.transact(() => Object.entries(patch).forEach(([k, v]) => runMap.set(k, v)))
    set({ status: 'running', by: me, language: lang.id, output: '', ok: undefined, note: 'Running', at: Date.now() })
    setOutputOpen(true)
    const result = await runner.run(lang.id as RunLanguage, code.toString(), (note) => set({ note }))
    set({ status: 'done', output: result.output, ok: result.ok, ms: result.ms, note: undefined })
  }, [runMap, code, lang, run.status, readOnly, mode, runner])

  function download() {
    if (!code) return
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([code.toString()], { type: 'text/plain' }))
    a.download = `${title.replace(/[^\w-]+/g, '_').toLowerCase() || 'solution'}.${lang.ext}`
    a.click()
    URL.revokeObjectURL(a.href)
  }

  async function copyInvite() {
    if (!room) return
    try {
      await navigator.clipboard.writeText(inviteUrl(room.invite_token))
      toast('success', 'Invite link copied.')
    } catch {
      toast('info', 'Select the link and copy it.')
    }
  }

  async function endRoom() {
    setConfirmEnd(false)
    try {
      await api('POST', `/rooms/${id}/end`)
      toast('success', 'Room ended. You can review the final code from Practice rooms.')
    } catch (e) {
      toast('error', (e as Error).message)
    }
  }

  // Draggable divider between the panes.
  function startDrag(e: React.PointerEvent) {
    const container = (e.currentTarget as HTMLElement).parentElement!
    const rect = container.getBoundingClientRect()
    const move = (ev: PointerEvent) => setSplit(Math.min(62, Math.max(22, ((ev.clientX - rect.left) / rect.width) * 100)))
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  // --- non-workspace states ---
  if (mode.kind === 'loading') return <PageLoader label="Opening the room…" />
  if (mode.kind === 'denied' || mode.kind === 'ended' || (mode.kind === 'live' && status === 'ended' && !isHost) || (status === 'failed' && mode.kind === 'live')) {
    const ended = mode.kind === 'ended' || status === 'ended'
    return (
      <div className="mx-auto max-w-lg px-4 py-24">
        <EmptyState icon={ended ? <IconCheck /> : <IconUsers />}
          title={ended ? 'This room has ended' : status === 'failed' ? "Couldn't join the room" : "You don't have access to this room"}
          action={<Link to="/"><Button variant="secondary">Go to Probe</Button></Link>}>
          {ended ? 'Thanks for practising. The host can review the final code.' : notice ?? (mode.kind === 'denied' ? mode.message : '')}
        </EmptyState>
      </div>
    )
  }
  if (mode.kind === 'live' && status === 'ended' && isHost) return <PageLoader label="Room ended. Opening the final code…" />
  if (!doc || !code || !problem || !timerMap) return <PageLoader label="Opening the room…" />

  const badge = readOnly ? { label: 'Read-only', tone: 'neutral' as const } : STATUS_BADGE[status]
  return (
    <div className="flex h-dvh flex-col bg-white dark:bg-slate-950">
      <PeerStyles peers={peers} />

      {/* Top bar */}
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-slate-200 px-3 sm:px-4 dark:border-slate-800">
        <Link to={isHost || readOnly ? '/rooms' : '/'} aria-label="Leave room"
          className="flex h-9 w-9 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white">
          {isHost || readOnly ? <IconArrowLeft size={18} /> : <LogoMark size={26} />}
        </Link>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-sm font-semibold">{title}</h1>
            <Badge tone={badge.tone} dot={status === 'live' && !readOnly}>{badge.label}</Badge>
          </div>
          <p className="hidden truncate text-xs text-slate-500 sm:block dark:text-slate-400">
            {readOnly ? 'Final code from this room' : 'Everyone here can edit · changes sync instantly'}
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2 sm:gap-3">
          <SharedTimer map={timerMap} readOnly={readOnly} />
          {!readOnly && <span className="hidden sm:block"><Participants peers={peers} /></span>}
          {isHost && room && (
            <Button size="sm" onClick={() => setInvite(true)}><IconUsers size={14} /><span className="hidden sm:inline">Invite</span></Button>
          )}
          {isHost && (
            <Button size="sm" variant="ghost" onClick={() => setConfirmEnd(true)} aria-label="End room"><IconStop size={14} /><span className="hidden md:inline">End</span></Button>
          )}
          <ThemeToggle />
        </div>
      </header>

      {notice && status !== 'failed' && (
        <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/60 dark:text-amber-100">
          {notice} <button className="ml-2 underline" onClick={() => setNotice(null)}>Dismiss</button>
        </div>
      )}
      {status === 'reconnecting' && (
        <div className="border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-center text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/60 dark:text-amber-200">
          Connection lost. Reconnecting… your edits are kept and will sync when you're back.
        </div>
      )}

      {/* Small screens: pane switcher */}
      <div className="flex shrink-0 border-b border-slate-200 lg:hidden dark:border-slate-800" role="tablist">
        {(['problem', 'code'] as const).map((p) => (
          <button key={p} role="tab" aria-selected={pane === p} onClick={() => setPane(p)}
            className={`flex-1 py-2.5 text-sm font-medium ${pane === p ? 'border-b-2 border-indigo-600 text-slate-900 dark:text-white' : 'text-slate-500'}`}>
            {p === 'problem' ? 'Problem' : 'Code'}
          </button>
        ))}
      </div>

      {/* Workspace */}
      <div className="relative flex min-h-0 flex-1" style={{ ['--split' as string]: `${split}%` }}>
        <section className={`min-h-0 flex-col border-r border-slate-200 dark:border-slate-800 ${pane === 'problem' ? 'flex' : 'hidden'} w-full lg:flex lg:w-[var(--split)]`}>
          <div className="flex h-11 shrink-0 items-center gap-2 border-b border-slate-100 px-4 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
            <IconFile size={14} />Problem
          </div>
          <div className="min-h-0 flex-1">
            <CollabEditor text={problem} client={client} language="markdown" readOnly={readOnly} minimal label="Problem statement" />
          </div>
        </section>

        <div role="separator" aria-orientation="vertical" aria-label="Resize panes" onPointerDown={startDrag}
          className="group absolute inset-y-0 z-10 hidden w-2 -translate-x-1 cursor-col-resize lg:block" style={{ left: `${split}%` }}>
          <div className="mx-auto h-full w-px bg-transparent transition-colors group-hover:bg-indigo-500" />
        </div>

        <section className={`min-h-0 min-w-0 flex-1 flex-col ${pane === 'code' ? 'flex' : 'hidden'} lg:flex`}>
          <div className="flex h-11 shrink-0 items-center gap-2 border-b border-slate-100 px-3 dark:border-slate-800">
            <IconCode size={14} className="ml-1 text-slate-400" />
            <select aria-label="Language" value={language} disabled={readOnly} onChange={(e) => changeLanguage(e.target.value)}
              className="rounded-md bg-transparent py-1 pl-1 pr-6 text-sm font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 disabled:opacity-70">
              {LANGUAGES.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
            </select>
            <div className="ml-auto flex items-center gap-2">
              <Button size="sm" variant="ghost" onClick={download} title="Download the code"><IconDownload size={14} /><span className="hidden sm:inline">Download</span></Button>
              {!readOnly && (
                lang.runnable ? (
                  <Button size="sm" onClick={runCode} loading={run.status === 'running'} title="Run (Ctrl+Enter)">
                    {run.status !== 'running' && <IconPlay size={14} />}Run
                  </Button>
                ) : (
                  <span className="text-xs text-slate-400" title="Running is available for Python and JavaScript">Run: Python & JS only</span>
                )
              )}
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <CollabEditor text={code} client={client} language={language} readOnly={readOnly} onRun={runCode} label="Code editor" />
          </div>
          <OutputPanel run={run} open={outputOpen} onToggle={() => setOutputOpen((o) => !o)} />
        </section>
      </div>

      {/* Status bar */}
      <footer className="flex h-7 shrink-0 items-center gap-4 border-t border-slate-200 bg-slate-50 px-4 text-[11px] text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
        <span>{lang.label}</span>
        {!readOnly && <span>{peers.length} {peers.length === 1 ? 'person' : 'people'} here</span>}
        {!readOnly && mode.kind === 'live' && <span className="ml-auto">You are {safeName(mode.me.name)}{isHost ? ' (host)' : ''}</span>}
      </footer>

      <Dialog open={invite} onClose={() => setInvite(false)} title="Invite people"
        footer={<Button onClick={() => setInvite(false)}>Done</Button>}>
        <div className="space-y-4">
          <p>Anyone with this link can join with just their name and edit the code. End the room to close the link.</p>
          {room && (
            <div className="flex gap-2">
              <input readOnly value={inviteUrl(room.invite_token)} onFocus={(e) => e.target.select()} aria-label="Invite link"
                className="h-10 min-w-0 flex-1 rounded-lg bg-slate-50 px-3 text-sm ring-1 ring-inset ring-slate-300 dark:bg-slate-950 dark:ring-slate-700" />
              <Button variant="secondary" onClick={copyInvite}><IconCopy size={16} />Copy</Button>
            </div>
          )}
          <Alert tone="info">Tip: one person writes the problem and asks follow-ups, the other solves out loud.</Alert>
        </div>
      </Dialog>

      <Dialog open={confirmEnd} onClose={() => setConfirmEnd(false)} title="End this room?"
        footer={<>
          <Button variant="secondary" onClick={() => setConfirmEnd(false)}>Keep going</Button>
          <Button variant="danger-solid" onClick={endRoom}>End room</Button>
        </>}>
        Everyone is disconnected and the invite link stops working. The final code is saved for you to review.
      </Dialog>
    </div>
  )
}

/** The owner's read-only view of an ended room, or null if this user isn't the owner. */
async function loadReview(id: string): Promise<Mode | null> {
  try {
    const [room, blob] = await Promise.all([api<RoomOut>('GET', `/rooms/${id}`), fetchArchive(id)])
    return { kind: 'review', room, doc: docFromArchive(blob) }
  } catch {
    return null
  }
}

async function fetchArchive(id: string): Promise<ArrayBuffer> {
  let res = await fetch(`/api/rooms/${id}/document`, { credentials: 'include' })
  if (res.status === 401) {
    await fetch('/api/auth/refresh', { method: 'POST', credentials: 'include' })
    res = await fetch(`/api/rooms/${id}/document`, { credentials: 'include' })
  }
  if (!res.ok) throw new ApiError(res.status, 'error', 'Could not load the room')
  return res.arrayBuffer()
}
