import { useEffect, useState } from 'react'

// Light / Dark / System. "System" follows the OS setting live. The choice is remembered in
// localStorage (a per-browser convenience; failures are ignored, e.g. in private windows).
// index.html applies the same logic before first paint, so there is no flash of light mode.

export type ThemeMode = 'light' | 'dark' | 'system'
const KEY = 'probe-theme'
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

  return [mode, setMode]
}

const NEXT: Record<ThemeMode, ThemeMode> = { system: 'light', light: 'dark', dark: 'system' }
const LABEL: Record<ThemeMode, string> = { system: 'System', light: 'Light', dark: 'Dark' }
const ICON: Record<ThemeMode, string> = { system: '◐', light: '☀', dark: '☾' }

export function ThemeToggle() {
  const [mode, setMode] = useTheme()
  return (
    <button
      type="button"
      onClick={() => setMode(NEXT[mode])}
      title={`Theme: ${LABEL[mode]} (click to change)`}
      aria-label={`Theme: ${LABEL[mode]}. Click to switch to ${LABEL[NEXT[mode]]}.`}
      className="flex items-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1 text-sm text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
    >
      <span aria-hidden="true">{ICON[mode]}</span>
      {LABEL[mode]}
    </button>
  )
}
