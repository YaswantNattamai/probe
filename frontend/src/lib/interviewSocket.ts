// Client side of the interview WebSocket protocol (v1, backend/app/ws/protocol.py).
// - Gets a fresh 60 s WebSocket token for every (re)connect.
// - Heartbeat: sends ping every 15 s.
// - Reconnects with backoff for up to 60 s after an unexpected drop.
// - Answers carry a client_turn_id. Answers not yet acknowledged by transcript.final are
//   resent with the SAME id after a reconnect, so the server can de-duplicate them.

import { api } from './api'

export type ServerEvent = { type: string; [key: string]: unknown }

const PROTOCOL_VERSION = 1
const PING_MS = 15_000
const RECONNECT_WINDOW_MS = 60_000
const NO_RECONNECT_CODES = new Set([1000, 4400, 4401, 4404, 4409, 4410]) // 4410: opened elsewhere

export interface SocketHandlers {
  onEvent: (e: ServerEvent) => void
  onAudio?: (frame: ArrayBuffer) => void
  onConnection: (state: 'connecting' | 'open' | 'reconnecting' | 'closed') => void
}

export class InterviewSocket {
  private ws: WebSocket | null = null
  private ping: number | undefined
  private unacked = new Map<string, string>() // client_turn_id -> text
  private dropAt = 0
  private closedByUser = false
  private sessionId: string
  private handlers: SocketHandlers
  private mode: 'text' | 'voice'

  constructor(sessionId: string, handlers: SocketHandlers, mode: 'text' | 'voice' = 'text') {
    this.sessionId = sessionId
    this.handlers = handlers
    this.mode = mode
  }

  async connect(): Promise<void> {
    this.handlers.onConnection(this.dropAt ? 'reconnecting' : 'connecting')
    const { token } = await api<{ token: string }>('POST', `/sessions/${this.sessionId}/ws-token`)
    // close() may have been called while we waited for the token (React StrictMode mounts,
    // unmounts and remounts effects in development). Opening anyway would create a second
    // connection that "takes over" the session from the live one.
    if (this.closedByUser) return
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${proto}://${location.host}/ws/interview/${this.sessionId}?token=${token}`)
    ws.binaryType = 'arraybuffer'
    this.ws = ws

    ws.onopen = () => {
      if (this.closedByUser) {
        ws.close(1000)
        return
      }
      this.dropAt = 0
      this.handlers.onConnection('open')
      this.send({ type: 'session.start', protocol_version: PROTOCOL_VERSION, mode: this.mode })
      for (const [id, text] of this.unacked) this.send({ type: 'user.text', text, client_turn_id: id })
      this.ping = window.setInterval(() => this.send({ type: 'ping' }), PING_MS)
    }
    ws.onmessage = (msg) => {
      if (msg.data instanceof ArrayBuffer) {
        this.handlers.onAudio?.(msg.data)
        return
      }
      const event = JSON.parse(msg.data as string) as ServerEvent
      if (event.type === 'session.mode') this.mode = event.mode as 'text' | 'voice'
      if (event.type === 'transcript.final') this.unacked.delete(event.client_turn_id as string)
      if (event.type !== 'pong') this.handlers.onEvent(event)
    }
    ws.onclose = (ev) => {
      window.clearInterval(this.ping)
      if (this.closedByUser) return // intentional (page left): don't touch the UI
      if (NO_RECONNECT_CODES.has(ev.code)) {
        this.handlers.onConnection('closed')
        return
      }
      this.dropAt ||= Date.now()
      if (Date.now() - this.dropAt > RECONNECT_WINDOW_MS) {
        this.handlers.onConnection('closed')
        return
      }
      this.handlers.onConnection('reconnecting')
      window.setTimeout(() => this.connect().catch(() => ws.onclose?.(ev)), 1000 + Math.random() * 1000)
    }
  }

  /** Connect again after a takeover or a lost connection ("Continue here"). */
  async reconnectNow(): Promise<void> {
    this.closedByUser = false
    this.dropAt = 0
    await this.connect()
  }

  answer(text: string): void {
    const id = crypto.randomUUID().replaceAll('-', '')
    this.unacked.set(id, text)
    this.send({ type: 'user.text', text, client_turn_id: id })
  }

  sendAudio(pcm: ArrayBuffer): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(pcm)
  }

  playbackFinished(utteranceId: string): void {
    this.send({ type: 'playback.finished', utterance_id: utteranceId })
  }

  pause(): void { this.send({ type: 'session.pause' }) }
  resume(): void { this.send({ type: 'session.resume' }) }
  end(): void { this.send({ type: 'session.end' }) }

  close(): void {
    this.closedByUser = true
    this.ws?.close(1000)
  }

  private send(msg: object): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg))
  }
}
