import { api } from './api'
import type { RoomToken } from './types'

// A room token lasts a few hours. It's kept per tab (sessionStorage) so a refresh or a
// reconnect doesn't ask a guest to join again; guests also keep the invite so an expired
// token can be renewed silently under the same name.
interface Saved {
  token: string
  name: string
  role: 'host' | 'guest'
  title: string
  invite?: string
  expiresAt: number
}

const key = (roomId: string) => `probe-room:${roomId}`

export function saveRoomToken(t: RoomToken, invite?: string): void {
  const saved: Saved = { token: t.token, name: t.name, role: t.role, title: t.title, invite, expiresAt: Date.now() + t.expires_in * 1000 }
  try {
    sessionStorage.setItem(key(t.room_id), JSON.stringify(saved))
  } catch {
    /* storage unavailable: the token still works for this page view */
  }
}

function readSaved(roomId: string): Saved | null {
  try {
    const raw = sessionStorage.getItem(key(roomId))
    return raw ? (JSON.parse(raw) as Saved) : null
  } catch {
    return null
  }
}

export interface Identity {
  name: string
  role: 'host' | 'guest'
  title?: string
}

/** A valid token for the room: cached, renewed via the invite (guests), or issued to the owner. */
export async function roomToken(roomId: string): Promise<{ token: string } & Identity> {
  const saved = readSaved(roomId)
  if (saved && saved.expiresAt > Date.now() + 60_000) return saved
  if (saved?.role === 'guest' && saved.invite) {
    const t = await api<RoomToken>('POST', `/rooms/invite/${saved.invite}/join`, { name: saved.name })
    saveRoomToken(t, saved.invite)
    return t
  }
  const t = await api<RoomToken>('POST', `/rooms/${roomId}/token`) // owner (needs to be logged in)
  saveRoomToken(t)
  return t
}

export function forgetRoomToken(roomId: string): void {
  try {
    sessionStorage.removeItem(key(roomId))
  } catch {
    /* nothing stored */
  }
}

export const inviteUrl = (inviteToken: string) => `${location.origin}/join/${inviteToken}`

export const GUEST_NAME_KEY = 'probe-guest-name'
