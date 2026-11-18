// Runs room code in the browser, isolated from the app (DECISIONS D39).
//
// Anyone in a room can edit the code, and whoever clicks Run executes it. So the code must not
// run with the app's privileges: inside the app's origin it could call /api with the viewer's
// cookies (e.g. delete their account). It therefore runs in:
//   1. an iframe with sandbox="allow-scripts" (opaque origin: no cookies, no storage, no DOM
//      access to the app), which starts
//   2. a Web Worker, so an infinite loop can't freeze the page; the parent enforces a time
//      limit by destroying the iframe, which terminates the worker.
// Python runs on Pyodide (CPython compiled to WebAssembly), loaded on first use from a CDN.

export type RunLanguage = 'python' | 'javascript'

export interface RunResult {
  ok: boolean
  output: string
  ms: number
  timedOut?: boolean
}

const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/'
const TIME_LIMIT_MS: Record<RunLanguage, number> = { javascript: 5_000, python: 20_000 }
const PY_FIRST_LOAD_MS = 60_000 // the first Python run downloads the runtime (~10 MB)
const MAX_OUTPUT = 20_000

// Source of the worker created inside the sandbox. It must be a MODULE worker (Pyodide no longer
// supports classic workers) created from a data: URL: in an opaque-origin sandbox, Chromium
// refuses module workers from blob: URLs and importScripts, but allows these (verified in Edge
// and Chrome).
const WORKER_SRC = `
let pyodide = null
const fmt = (v) => {
  if (typeof v === 'string') return v
  try { return JSON.stringify(v, null, 0) ?? String(v) } catch { return String(v) }
}
self.onmessage = async (e) => {
  const { language, code } = e.data
  const out = []
  const write = (s) => out.push(String(s))
  const start = performance.now()
  try {
    if (language === 'javascript') {
      const cons = {
        log: (...a) => write(a.map(fmt).join(' ')),
        info: (...a) => write(a.map(fmt).join(' ')),
        warn: (...a) => write('warning: ' + a.map(fmt).join(' ')),
        error: (...a) => write('error: ' + a.map(fmt).join(' ')),
      }
      // An async function, so top-level await works (e.g. await fetch(...)).
      const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
      await new AsyncFunction('console', '"use strict";\\n' + code)(cons)
    } else {
      if (!pyodide) {
        self.postMessage({ type: 'status', text: 'Loading Python (first run only)…' })
        const mod = await import('${PYODIDE}pyodide.mjs')
        pyodide = await mod.loadPyodide({ indexURL: '${PYODIDE}' })
        self.postMessage({ type: 'status', text: 'Running…' })
      }
      pyodide.setStdout({ batched: write })
      pyodide.setStderr({ batched: write })
      await pyodide.runPythonAsync(code)
    }
    self.postMessage({ type: 'done', ok: true, output: out.join('\\n'), ms: performance.now() - start })
  } catch (err) {
    write(String((err && err.message) || err))
    self.postMessage({ type: 'done', ok: false, output: out.join('\\n'), ms: performance.now() - start })
  }
}
`

const FRAME_SRC = `<!doctype html><meta charset="utf-8"><script>
const worker = new Worker('data:text/javascript;charset=utf-8,' + encodeURIComponent(${JSON.stringify(WORKER_SRC)}), { type: 'module' })
worker.onmessage = (e) => parent.postMessage(e.data, '*')
worker.onerror = (e) => parent.postMessage({ type: 'done', ok: false, output: String(e.message || 'Worker error'), ms: 0 }, '*')
addEventListener('message', (e) => { if (e.source === parent) worker.postMessage(e.data) })
parent.postMessage({ type: 'ready' }, '*')
</script>`

export class CodeRunner {
  private frame: HTMLIFrameElement | null = null
  private ready: Promise<void> | null = null
  private pythonLoaded = false

  private boot(): Promise<void> {
    if (this.ready && this.frame) return this.ready
    const frame = document.createElement('iframe')
    frame.setAttribute('sandbox', 'allow-scripts')
    frame.setAttribute('aria-hidden', 'true')
    frame.style.display = 'none'
    frame.srcdoc = FRAME_SRC
    this.frame = frame
    this.pythonLoaded = false
    this.ready = new Promise((resolve) => {
      const onReady = (e: MessageEvent) => {
        if (e.source === frame.contentWindow && e.data?.type === 'ready') {
          window.removeEventListener('message', onReady)
          resolve()
        }
      }
      window.addEventListener('message', onReady)
    })
    document.body.appendChild(frame)
    return this.ready
  }

  /** Destroying the iframe terminates its worker (and any runaway loop). */
  reset(): void {
    this.frame?.remove()
    this.frame = null
    this.ready = null
  }

  async run(language: RunLanguage, code: string, onStatus?: (text: string) => void): Promise<RunResult> {
    await this.boot()
    const frame = this.frame!
    const limit = TIME_LIMIT_MS[language] + (language === 'python' && !this.pythonLoaded ? PY_FIRST_LOAD_MS : 0)
    return new Promise((resolve) => {
      const started = performance.now()
      const finish = (r: RunResult) => {
        window.clearTimeout(timer)
        window.removeEventListener('message', onMessage)
        resolve({ ...r, output: r.output.length > MAX_OUTPUT ? r.output.slice(0, MAX_OUTPUT) + '\n… output truncated' : r.output })
      }
      const onMessage = (e: MessageEvent) => {
        if (e.source !== frame.contentWindow) return // only our sandbox may answer
        const d = e.data as { type?: string; text?: string; ok?: boolean; output?: string; ms?: number }
        if (d.type === 'status' && d.text) onStatus?.(d.text)
        if (d.type === 'done') {
          if (language === 'python') this.pythonLoaded = true
          finish({ ok: !!d.ok, output: d.output ?? '', ms: Math.round(d.ms ?? 0) })
        }
      }
      const timer = window.setTimeout(() => {
        this.reset()
        finish({
          ok: false,
          timedOut: true,
          output: `Stopped after ${Math.round(limit / 1000)} s. Is there an infinite loop?`,
          ms: Math.round(performance.now() - started),
        })
      }, limit)
      window.addEventListener('message', onMessage)
      frame.contentWindow?.postMessage({ language, code }, '*')
    })
  }
}
