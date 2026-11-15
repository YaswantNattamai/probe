import { useState, type FormEvent } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { IconCheck, IconEye, IconEyeOff, IconMic, IconQuote, IconTarget } from '../icons'
import { useAuth } from '../lib/auth'
import { ThemeToggle } from '../lib/theme'
import { Alert, Button, Field, Input, Logo, useTitle } from '../ui'

const POINTS = [
  { icon: IconMic, text: 'A real-time voice interviewer that follows up, challenges claims and can be interrupted.' },
  { icon: IconTarget, text: 'Questions about your own projects, plus DBMS, OS, networks, DSA and OOP rounds.' },
  { icon: IconQuote, text: 'Feedback that quotes what you actually said, and a practice loop to improve it.' },
]

export default function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const isLogin = mode === 'login'
  useTitle(isLogin ? 'Log in' : 'Create your account')
  const { user, login, register } = useAuth()
  const location = useLocation()
  const from = (location.state as { from?: string } | null)?.from
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const [touched, setTouched] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [registered, setRegistered] = useState(false)

  const pwError = !isLogin && touched && password.length > 0 && password.length < 8
    ? 'Use at least 8 characters.' : null

  async function submit(e: FormEvent) {
    e.preventDefault()
    setTouched(true)
    if (!isLogin && password.length < 8) return
    setBusy(true)
    setError(null)
    try {
      if (!isLogin) setRegistered(true)
      await (isLogin ? login : register)(email.trim(), password)
    } catch (err) {
      setRegistered(false)
      setError((err as Error).message)
      setBusy(false)
    }
  }

  // Redirect once signed in (also covers visiting /login while already signed in).
  // New accounts start by uploading a resume; returning users go back where they were.
  if (user) return <Navigate to={registered ? '/profile' : from || '/interviews'} replace />

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <aside className="relative hidden overflow-hidden bg-gradient-to-br from-indigo-600 via-indigo-700 to-violet-800 p-12 text-white lg:flex lg:flex-col">
        <div className="absolute -right-24 -top-24 h-96 w-96 rounded-full bg-white/10 blur-3xl" aria-hidden="true" />
        <Link to="/" className="relative inline-flex items-center gap-2 text-lg font-semibold">
          <Logo inverted />
        </Link>
        <div className="relative mt-auto max-w-md space-y-8">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight">
            Practise the interview before it counts.
          </h2>
          <ul className="space-y-5">
            {POINTS.map(({ icon: Icon, text }) => (
              <li key={text} className="flex gap-3 text-indigo-100">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <Icon size={16} />
                </span>
                <span className="text-sm leading-relaxed">{text}</span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative mt-12 text-xs text-indigo-200">Your resume and answers are only used to run your interviews.</p>
      </aside>

      <main className="flex flex-col px-6 py-8 sm:px-12">
        <div className="flex items-center justify-between">
          <Link to="/" className="lg:invisible"><Logo /></Link>
          <ThemeToggle />
        </div>
        <div className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center py-12">
          <h1 className="text-2xl font-semibold tracking-tight">
            {isLogin ? 'Welcome back' : 'Create your account'}
          </h1>
          <p className="mt-1.5 text-sm text-slate-500 dark:text-slate-400">
            {isLogin ? 'Log in to continue practising.' : 'Free to use. Takes less than a minute.'}
          </p>

          <form onSubmit={submit} className="mt-8 space-y-5" noValidate>
            {error && <Alert tone="error">{error}</Alert>}
            <Field label="Email">
              <Input type="email" autoComplete="email" required autoFocus value={email}
                placeholder="you@example.com" onChange={(e) => setEmail(e.target.value)} />
            </Field>
            <Field label="Password" error={pwError} hint={isLogin ? undefined : 'At least 8 characters.'}>
              <div className="relative">
                <Input type={show ? 'text' : 'password'} required minLength={isLogin ? undefined : 8}
                  autoComplete={isLogin ? 'current-password' : 'new-password'} value={password}
                  className="pr-10" onBlur={() => setTouched(true)}
                  onChange={(e) => setPassword(e.target.value)} />
                <button type="button" onClick={() => setShow((s) => !s)}
                  aria-label={show ? 'Hide password' : 'Show password'}
                  className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-slate-400 hover:text-slate-600 dark:hover:text-slate-200">
                  {show ? <IconEyeOff size={16} /> : <IconEye size={16} />}
                </button>
              </div>
            </Field>
            <Button type="submit" size="lg" className="w-full" loading={busy} disabled={!email || !password}>
              {isLogin ? 'Log in' : 'Create account'}
            </Button>
          </form>

          {!isLogin && (
            <ul className="mt-6 space-y-2 text-xs text-slate-500 dark:text-slate-400">
              {['Upload your resume and review what we extracted', 'Start a voice or text interview', 'Get an evidence-based report and practise'].map((t) => (
                <li key={t} className="flex items-center gap-2"><IconCheck size={14} className="text-emerald-600" />{t}</li>
              ))}
            </ul>
          )}

          <p className="mt-8 text-center text-sm text-slate-500 dark:text-slate-400">
            {isLogin ? "Don't have an account? " : 'Already have an account? '}
            <Link to={isLogin ? '/signup' : '/login'} state={location.state}
              className="font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400">
              {isLogin ? 'Sign up' : 'Log in'}
            </Link>
          </p>
        </div>
      </main>
    </div>
  )
}
