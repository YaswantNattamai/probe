// Real-time sync for practice rooms (server side: backend/app/ws/rooms.py, DECISIONS D39).
//
// The document is a Yjs CRDT: every local change produces a small binary update that can be
// applied by every other client in any order, any number of times, with the same result. The
// server just stores and relays updates, so there are no merge conflicts to resolve anywhere.
// Presence (cursor, selection, name, colour) uses the y-protocols awareness protocol.
//
// Frames: [type byte][payload]. 0 = document update, 1 = awareness update.

import * as Y from 'yjs'
import {
  Awareness,
  applyAwarenessUpdate,
  encodeAwarenessUpdate,
  removeAwarenessStates,
} from 'y-protocols/awareness'

const UPDATE = 0
const AWARENESS = 1
const PING_MS = 20_000

export type RoomStatus = 'connecting' | 'syncing' | 'live' | 'reconnecting' | 'ended' | 'failed'

export interface Peer {
  clientId: number
  name: string
  color: string
  role: 'host' | 'guest'
  isMe: boolean
}

// Distinct, readable on light and dark editors.
export const PEER_COLORS = ['#6366f1', '#ec4899', '#f59e0b', '#10b981', '#06b6d4', '#ef4444', '#8b5cf6', '#84cc16']

/** A remote peer's fields come from the network: never trust them for CSS or markup. */
export function safeColor(c: unknown): string {
  return typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c) ? c : '#64748b'
}
export function safeName(n: unknown): string {
  return typeof n === 'string' ? n.replace(/[^\p{L}\p{N} ._'-]/gu, '').slice(0, 40) || 'Guest' : 'Guest'
}

export class RoomClient {
  readonly doc = new Y.Doc()
  readonly awareness = new Awareness(this.doc)
  private ws: WebSocket | null = null
  private closed = false
  private attempt = 0
  private ping: number | undefined
  private pending: Uint8Array[] = [] // local edits made while disconnected
  private roomId: string
  private getToken: () => Promise<string>
  private onStatus: (status: RoomStatus, detail?: string) => void

  constructor(roomId: string, getToken: () => Promise<string>, onStatus: (s: RoomStatus, detail?: string) => void) {
    this.roomId = roomId
    this.getToken = getToken
    this.onStatus = onStatus

    this.doc.on('update', (update: Uint8Array, origin: unknown) => {
      if (origin === this) return // came from the server: don't send it back
      if (this.open) this.frame(UPDATE, update)
      else this.pending.push(update)
    })
    this.awareness.on('update', ({ added, updated, removed }: { added: number[]; updated: number[]; removed: number[] }, origin: unknown) => {
      if (origin === 'local') {
        this.frame(AWARENESS, encodeAwarenessUpdate(this.awareness, added.concat(updated, removed)))
      } else if (added.length) {
        // Someone new appeared: announce ourselves now instead of at our next 15 s renewal.
        this.frame(AWARENESS, encodeAwarenessUpdate(this.awareness, [this.doc.clientID]))
      }
    })
  }

  private get open(): boolean {
    return this.ws?.readyState === WebSocket.OPEN
  }

  private frame(type: number, payload: Uint8Array): void {
    if (!this.open) return
    const out = new Uint8Array(payload.length + 1)
    out[0] = type
    out.set(payload, 1)
    this.ws!.send(out)
  }

  async connect(): Promise<void> {
    this.onStatus(this.attempt ? 'reconnecting' : 'connecting')
    let token: string
    try {
      token = await this.getToken()
    } catch (e) {
      const status = (e as { status?: number }).status
      if (status === 410) return this.onStatus('ended')
      if (status === 404 || status === 401 || status === 403) return this.onStatus('failed', (e as Error).message)
      return this.retryLater()
    }
    if (this.closed) return // unmounted while the token request was in flight
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${proto}://${location.host}/ws/room/${this.roomId}?token=${encodeURIComponent(token)}`)
    ws.binaryType = 'arraybuffer'
    this.ws = ws

    ws.onopen = () => {
      if (this.closed) return ws.close(1000)
      this.attempt = 0
      this.onStatus('syncing')
      if (this.pending.length) {
        this.frame(UPDATE, Y.mergeUpdates(this.pending)) // edits made while offline
        this.pending = []
      }
      if (this.awareness.getLocalState()) {
        this.frame(AWARENESS, encodeAwarenessUpdate(this.awareness, [this.doc.clientID]))
      }
      this.ping = window.setInterval(() => ws.readyState === WebSocket.OPEN && ws.send('{"type":"ping"}'), PING_MS)
    }
    ws.onmessage = (msg) => {
      if (msg.data instanceof ArrayBuffer) {
        const data = new Uint8Array(msg.data)
        const payload = data.subarray(1)
        if (data[0] === UPDATE) Y.applyUpdate(this.doc, payload, this)
        else if (data[0] === AWARENESS) applyAwarenessUpdate(this.awareness, payload, this)
        return
      }
      const event = JSON.parse(msg.data as string) as { type: string; code?: string; message?: string }
      if (event.type === 'room.synced') this.onStatus('live')
      else if (event.type === 'room.ended') this.onStatus('ended')
      else if (event.type === 'error' && (event.code === 'room_full' || event.code === 'frame_too_large')) {
        this.onStatus('live', event.message)
      }
    }
    ws.onclose = (ev) => {
      window.clearInterval(this.ping)
      if (this.closed) return
      if (ev.code === 4409) return this.onStatus('ended')
      if (ev.code === 4429) return this.onStatus('failed', 'This room is full (8 people).')
      if (ev.code === 4404) return this.onStatus('failed', 'This room no longer exists.')
      this.retryLater() // 4401 (expired token) included: getToken() fetches a fresh one
    }
  }

  private retryLater(): void {
    if (this.closed) return
    this.attempt += 1
    this.onStatus('reconnecting')
    const delay = Math.min(10_000, 500 * 2 ** Math.min(this.attempt, 5)) * (0.5 + Math.random() / 2)
    window.setTimeout(() => void this.connect(), delay)
  }

  /** Leave: tell the others we're gone, then close. */
  close(): void {
    if (this.closed) return
    removeAwarenessStates(this.awareness, [this.doc.clientID], 'local')
    this.closed = true
    window.clearInterval(this.ping)
    this.ws?.close(1000)
    this.awareness.destroy()
    this.doc.destroy()
  }

  peers(): Peer[] {
    const out: Peer[] = []
    this.awareness.getStates().forEach((state, clientId) => {
      const u = (state as { user?: { name?: unknown; color?: unknown; role?: unknown } }).user
      if (!u) return
      out.push({
        clientId,
        name: safeName(u.name),
        color: safeColor(u.color),
        role: u.role === 'host' ? 'host' : 'guest',
        isMe: clientId === this.doc.clientID,
      })
    })
    return out.sort((a, b) => Number(b.isMe) - Number(a.isMe) || Number(b.role === 'host') - Number(a.role === 'host'))
  }
}

/** Decode a room archive (4-byte length-prefixed updates) into a document, for read-only review. */
export function docFromArchive(blob: ArrayBuffer): Y.Doc {
  const doc = new Y.Doc()
  const view = new DataView(blob)
  let i = 0
  while (i + 4 <= blob.byteLength) {
    const n = view.getUint32(i)
    Y.applyUpdate(doc, new Uint8Array(blob, i + 4, n))
    i += 4 + n
  }
  return doc
}
