// Monaco (the editor that powers VS Code), configured once. Only the practice-room route
// imports this module, so the editor's weight never lands on the rest of the site.
import * as monaco from 'monaco-editor'
import EditorWorker from 'monaco-editor/editor/editor.worker?worker'
import TsWorker from 'monaco-editor/language/typescript/ts.worker?worker'

self.MonacoEnvironment = {
  getWorker(_id: string, label: string) {
    return label === 'typescript' || label === 'javascript' ? new TsWorker() : new EditorWorker()
  },
}

// Themes matched to the app's slate palette.
monaco.editor.defineTheme('probe-light', {
  base: 'vs',
  inherit: true,
  rules: [],
  colors: {
    'editor.background': '#ffffff',
    'editorLineNumber.foreground': '#94a3b8',
    'editorLineNumber.activeForeground': '#475569',
    'editor.lineHighlightBackground': '#f8fafc',
    'editorIndentGuide.background1': '#e2e8f0',
    'editorGutter.background': '#ffffff',
  },
})
monaco.editor.defineTheme('probe-dark', {
  base: 'vs-dark',
  inherit: true,
  rules: [],
  colors: {
    'editor.background': '#0b1120',
    'editorLineNumber.foreground': '#475569',
    'editorLineNumber.activeForeground': '#cbd5e1',
    'editor.lineHighlightBackground': '#111a2e',
    'editorIndentGuide.background1': '#1e293b',
    'editorGutter.background': '#0b1120',
  },
})

export const themeName = () => (document.documentElement.classList.contains('dark') ? 'probe-dark' : 'probe-light')

/** Follow the app's light/dark switch live. */
export function followAppTheme(): () => void {
  monaco.editor.setTheme(themeName())
  const observer = new MutationObserver(() => monaco.editor.setTheme(themeName()))
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
  return () => observer.disconnect()
}

export { monaco }
