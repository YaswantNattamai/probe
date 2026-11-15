import { IconMonitor, IconMoon, IconSun } from '../icons'
import { IconButton, Segmented } from '../ui'
import { useCallback, useEffect, useState } from 'react'

// Light / Dark / System. "System" follows the OS setting live. The choice is remembered in
// localStorage (a per-browser convenience; failures are ignored, e.g. in private windows).
// index.html applies the same logic before first paint, so there is no flash of light mode.

export type ThemeMode = 'light' | 'dark' | 'system'
const KEY = 'probe-theme'
const SYNC_EVENT = 'probe-theme-change'
const media = () => window.matchMedia('(prefers-color-scheme: dark)')

function readMode(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'light' || v === 'dark' ? v : 'system'
  } catch {
    return 'system'
  }
}

function apply(mode: ThemeMode): void {
  const dark = mode === 'dark' || (mode === 'system' && media().matches)
  document.documentElement.classList.toggle('dark', dark)
}

export function useTheme(): [ThemeMode, (m: ThemeMode) => void] {
  const [mode, setMode] = useState<ThemeMode>(readMode)

  useEffect(() => {
    apply(mode)
    try {
      if (mode === 'system') localStorage.removeItem(KEY)
      else localStorage.setItem(KEY, mode)
    } catch {
      /* storage unavailable: the theme still applies for this visit */
    }
    if (mode !== 'system') return
    const mq = media()
    const onChange = () => apply('system')
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [mode])

  // Several controls can be on screen at once (header + settings): keep them in sync.
  useEffect(() => {
    const onSync = (e: Event) => setMode((e as CustomEvent<ThemeMode>).detail)
    window.addEventListener(SYNC_EVENT, onSync)
    return () => window.removeEventListener(SYNC_EVENT, onSync)
  }, [])
  const update = useCallback((m: ThemeMode) => {
    window.dispatchEvent(new CustomEvent(SYNC_EVENT, { detail: m }))
  }, [])

  return [mode, update]
}

const NEXT: Record<ThemeMode, ThemeMode> = { system: 'light', light: 'dark', dark: 'system' }
const LABEL: Record<ThemeMode, string> = { system: 'System', light: 'Light', dark: 'Dark' }
const ICON = { system: IconMonitor, light: IconSun, dark: IconMoon }

/** Compact header control: cycles System -> Light -> Dark. */
export function ThemeToggle() {
  const [mode, setMode] = useTheme()
  const Icon = ICON[mode]
  return (
    <IconButton
      onClick={() => setMode(NEXT[mode])}
      label={`Theme: ${LABEL[mode]}. Click to switch to ${LABEL[NEXT[mode]]}.`}
    >
      <Icon />
    </IconButton>
  )
}

/** Full selector for the settings page. */
export function ThemeSelect() {
  const [mode, setMode] = useTheme()
  return (
    <Segmented
      label="Theme"
      value={mode}
      onChange={setMode}
      options={(['system', 'light', 'dark'] as ThemeMode[]).map((m) => {
        const Icon = ICON[m]
        return { value: m, label: <><Icon size={16} />{LABEL[m]}</> }
      })}
    />
  )
}
