import { Link } from 'react-router-dom'
import {
  IconArrowRight, IconBook, IconChart, IconFile, IconMic, IconQuote, IconRefresh, IconShield, IconTarget, IconUsers, IconZap,
} from '../icons'
import { ThemeToggle } from '../lib/theme'
import { Avatar, Button, Logo, useTitle } from '../ui'

const FEATURES = [
  { icon: IconMic, title: 'A real conversation', text: 'Speak naturally. The interviewer replies in real time, follows up when you are vague, and stops when you interrupt it.' },
  { icon: IconTarget, title: 'About your own work', text: 'Questions come from your resume: the problem, your decisions, trade-offs and results. Claims like "500 users" get challenged.' },
  { icon: IconBook, title: 'CS fundamentals rounds', text: 'DBMS, operating systems, networks, data structures and OOP, at the difficulty you choose, with new questions each time.' },
  { icon: IconQuote, title: 'Feedback with evidence', text: 'Every score quotes what you actually said. No generic advice and no invented facts in the suggested answers.' },
  { icon: IconRefresh, title: 'A coach that plans your prep', text: 'Set your interview date. Your AI coach reads your reports, builds a day-by-day plan, and adapts it after every interview.' },
  { icon: IconUsers, title: 'Mock coding rounds with friends', text: 'A shared code editor with live cursors, a timer and Run for Python and JavaScript. Friends join from a link, no account needed.' },
]

const STEPS = [
  { icon: IconFile, title: 'Upload your resume', text: 'We extract your projects and experience. You review and correct them.' },
  { icon: IconMic, title: 'Take the interview', text: 'Voice or text, 5 to 45 minutes, friendly or strict interviewer.' },
  { icon: IconChart, title: 'Get your report', text: 'Scores, quotes, delivery metrics and stronger versions of your answers.' },
]

function ConversationPreview() {
  const lines = [
    { ai: true, text: 'You mentioned SketchGuess handled 500 concurrent players. How did you measure that?' },
    { ai: false, text: 'We ran a load test with k6 and watched the WebSocket server until latency went above 200 ms…' },
    { ai: true, text: 'What was the bottleneck at that point, and what did you change?' },
  ]
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xl shadow-indigo-500/5 dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-4 flex items-center justify-between border-b border-slate-100 pb-3 dark:border-slate-800">
        <div className="flex items-center gap-2 text-sm font-medium">
          <span className="h-2 w-2 rounded-full bg-red-500" aria-hidden="true" /> Live interview
        </div>
        <span className="font-mono text-sm text-slate-500 dark:text-slate-400">12:41</span>
      </div>
      <div className="space-y-4">
        {lines.map((l, i) => (
          <div key={i} className={`flex gap-3 ${l.ai ? '' : 'flex-row-reverse'}`}>
            <Avatar name={l.ai ? 'Probe' : 'You'} kind={l.ai ? 'ai' : 'user'} size={30} />
            <p className={`max-w-[80%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${l.ai
              ? 'rounded-tl-sm bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-100'
              : 'rounded-tr-sm bg-indigo-600 text-white'}`}>{l.text}</p>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function Landing() {
  useTitle('')
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
        <Logo />
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <Link to="/login"><Button variant="ghost" size="sm">Log in</Button></Link>
          <Link to="/signup"><Button size="sm">Get started</Button></Link>
        </div>
      </header>

      <section className="mx-auto grid max-w-6xl items-center gap-12 px-4 pb-20 pt-12 sm:px-6 lg:grid-cols-2 lg:pt-20">
        <div>
          <span className="inline-flex items-center gap-2 rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 ring-1 ring-inset ring-indigo-600/15 dark:bg-indigo-950 dark:text-indigo-300">
            <IconZap size={14} /> Real-time voice mock interviews
          </span>
          <h1 className="mt-5 text-4xl font-semibold tracking-tight text-slate-900 sm:text-5xl dark:text-white">
            The interviewer that asks about <span className="text-indigo-600 dark:text-indigo-400">your</span> projects.
          </h1>
          <p className="mt-5 max-w-xl text-lg leading-relaxed text-slate-600 dark:text-slate-400">
            Probe interviews you out loud about your resume and CS fundamentals, follows up like a real
            engineer, and shows you exactly how to answer better.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link to="/signup"><Button size="lg">Start practising free <IconArrowRight size={18} /></Button></Link>
            <Link to="/login"><Button size="lg" variant="secondary">I have an account</Button></Link>
          </div>
          <p className="mt-4 flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
            <IconShield size={14} /> Your resume and answers are only used to run your interviews.
          </p>
        </div>
        <ConversationPreview />
      </section>

      <section className="border-y border-slate-200 bg-white py-20 dark:border-slate-800 dark:bg-slate-900/40">
        <div className="mx-auto max-w-6xl px-4 sm:px-6">
          <h2 className="text-center text-2xl font-semibold tracking-tight">How it works</h2>
          <div className="mt-10 grid gap-6 md:grid-cols-3">
            {STEPS.map((s, i) => (
              <div key={s.title} className="relative rounded-2xl border border-slate-200 p-6 dark:border-slate-800">
                <span className="absolute right-5 top-5 text-sm font-semibold text-slate-300 dark:text-slate-700">0{i + 1}</span>
                <s.icon className="text-indigo-600 dark:text-indigo-400" size={22} />
                <h3 className="mt-4 font-semibold">{s.title}</h3>
                <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{s.text}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
        <h2 className="text-center text-2xl font-semibold tracking-tight">Built to make you better, not just busy</h2>
        <div className="mt-10 grid gap-x-8 gap-y-10 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f) => (
            <div key={f.title}>
              <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-950 dark:text-indigo-300">
                <f.icon size={20} />
              </span>
              <h3 className="mt-4 font-semibold">{f.title}</h3>
              <p className="mt-1 text-sm leading-relaxed text-slate-600 dark:text-slate-400">{f.text}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 pb-20 sm:px-6">
        <div className="rounded-3xl bg-gradient-to-br from-indigo-600 to-violet-700 px-8 py-14 text-center text-white">
          <h2 className="text-3xl font-semibold tracking-tight">Your next interview is closer than you think.</h2>
          <p className="mx-auto mt-3 max-w-xl text-indigo-100">Take a 5-minute practice round now and see your first report.</p>
          <Link to="/signup" className="mt-8 inline-block">
            <Button size="lg" variant="secondary">Create a free account <IconArrowRight size={18} /></Button>
          </Link>
        </div>
      </section>

      <footer className="border-t border-slate-200 dark:border-slate-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-8 text-sm text-slate-500 sm:px-6 dark:text-slate-400">
          <Logo />
          <span>© {new Date().getFullYear()} Probe</span>
        </div>
      </footer>
    </div>
  )
}
