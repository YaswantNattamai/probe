import { Component, lazy, Suspense, useEffect, useRef, useState, type ErrorInfo, type ReactNode } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  IconCalendar, IconChart, IconCode, IconList, IconLogOut, IconMenu, IconPlus, IconSettings, IconUser, IconX,
} from './icons'
import { AuthProvider, useAuth } from './lib/auth'
import { ThemeToggle } from './lib/theme'
import AuthPage from './pages/AuthPage'
import History from './pages/History'
import Interview from './pages/Interview'
import Interviews from './pages/Interviews'
import JoinRoom from './pages/JoinRoom'
import Landing from './pages/Landing'
import NewInterview from './pages/NewInterview'
import Plan from './pages/Plan'
import Profile from './pages/Profile'
import Report, { SharedReport } from './pages/Report'
import Rooms from './pages/Rooms'
import Settings from './pages/Settings'
import { Avatar, Button, EmptyState, Logo, PageLoader, ToastProvider, useTitle } from './ui'

// The code editor is large: load it only when someone opens a practice room.
const RoomWorkspace = lazy(() => import('./pages/RoomWorkspace'))

const NAV = [
  { to: '/plan', label: 'Prep plan', icon: IconCalendar, end: false },
  { to: '/interviews', label: 'Interviews', icon: IconList, end: true },
  { to: '/rooms', label: 'Practice rooms', icon: IconCode, end: false },
  { to: '/history', label: 'Progress', icon: IconChart, end: false },
  { to: '/profile', label: 'Profile', icon: IconUser, end: false },
]

function UserMenu() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !ref.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])
  if (!user) return null
  const item = 'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
  return (
    <div className="relative" ref={ref}>
      <button onClick={() => setOpen((o) => !o)} aria-haspopup="menu" aria-expanded={open} aria-label="Account menu"
        className="rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500">
        <Avatar name={user.email} size={34} />
      </button>
      {open && (
        <div role="menu" className="toast-in absolute right-0 z-40 mt-2 w-60 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg dark:border-slate-700 dark:bg-slate-900">
          <div className="px-2.5 py-2">
            <p className="text-xs text-slate-500 dark:text-slate-400">Signed in as</p>
            <p className="truncate text-sm font-medium">{user.email}</p>
          </div>
          <div className="my-1 h-px bg-slate-100 dark:bg-slate-800" />
          <Link role="menuitem" to="/settings" className={item} onClick={() => setOpen(false)}>
            <IconSettings size={16} /> Settings
          </Link>
          <button role="menuitem" className={item} onClick={async () => {
            setOpen(false)
            await logout()
            navigate('/login')
          }}>
            <IconLogOut size={16} /> Log out
          </button>
        </div>
      )}
    </div>
  )
}

function Header() {
  const [mobile, setMobile] = useState(false)
  const location = useLocation()
  useEffect(() => setMobile(false), [location.pathname])
  const link = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${isActive
      ? 'bg-slate-100 text-slate-900 dark:bg-slate-800 dark:text-white'
      : 'text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white'}`
  return (
    <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/80 backdrop-blur-md dark:border-slate-800/80 dark:bg-slate-950/80">
      <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-4 sm:px-6">
        <Link to="/interviews" aria-label="Probe home"><Logo /></Link>
        <nav className="hidden items-center gap-1 md:flex" aria-label="Main">
          {NAV.map((n) => <NavLink key={n.to} to={n.to} end={n.end} className={link}>{n.label}</NavLink>)}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <Link to="/interviews/new" className="hidden sm:block">
            <Button size="sm"><IconPlus size={16} />New interview</Button>
          </Link>
          <ThemeToggle />
          <UserMenu />
          <button className="rounded-lg p-2 text-slate-600 md:hidden dark:text-slate-300" aria-label="Open menu"
            aria-expanded={mobile} onClick={() => setMobile((m) => !m)}>
            {mobile ? <IconX /> : <IconMenu />}
          </button>
        </div>
      </div>
      {mobile && (
        <nav className="space-y-1 border-t border-slate-200 px-4 py-3 md:hidden dark:border-slate-800" aria-label="Mobile">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={link}><n.icon size={16} />{n.label}</NavLink>
          ))}
          <NavLink to="/interviews/new" className={link}><IconPlus size={16} />New interview</NavLink>
        </nav>
      )}
    </header>
  )
}

function Footer() {
  return (
    <footer className="mt-16 border-t border-slate-200 dark:border-slate-800">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-4 py-6 text-xs text-slate-500 sm:px-6 dark:text-slate-400">
        <span>© {new Date().getFullYear()} Probe. Practice interviews, real feedback.</span>
        <span>Your resume and answers are only used to run your interviews.</span>
      </div>
    </footer>
  )
}

/** Signed-in layout: header, page content, footer. Redirects to login (and back) when signed out. */
function AppLayout() {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <PageLoader />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  return (
    <div className="flex min-h-screen flex-col">
      <Header />
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
        <ErrorBoundary key={location.pathname}><Outlet /></ErrorBoundary>
      </main>
      <Footer />
    </div>
  )
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <PageLoader />
  return user ? <Navigate to="/interviews" replace /> : <>{children}</>
}

/** The auth page handles its own redirect, so it can send new accounts to /profile. */
function AuthRoute({ mode }: { mode: 'login' | 'register' }) {
  const { loading } = useAuth()
  return loading ? <PageLoader /> : <AuthPage mode={mode} />
}

function NotFound() {
  useTitle('Page not found')
  return (
    <div className="mx-auto max-w-lg py-20">
      <EmptyState icon={<span className="text-lg font-semibold">404</span>} title="We couldn't find that page"
        action={<Link to="/"><Button>Go home</Button></Link>}>
        The link may be broken, or the page may have moved.
      </EmptyState>
    </div>
  )
}

class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('UI error', error, info.componentStack)
  }
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div className="mx-auto max-w-lg py-16">
        <EmptyState icon={<IconX />} title="Something went wrong on this page"
          action={<Button onClick={() => location.reload()}>Reload the page</Button>}>
          Your interviews and answers are saved. Reloading usually fixes this.
        </EmptyState>
      </div>
    )
  }
}

export default function App() {
  return (
    <ToastProvider>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/" element={<PublicOnly><Landing /></PublicOnly>} />
            <Route path="/login" element={<AuthRoute mode="login" />} />
            <Route path="/signup" element={<AuthRoute mode="register" />} />
            <Route path="/shared/:token" element={<SharedReport />} />
            <Route path="/join/:invite" element={<JoinRoom />} />
            <Route path="/room/:id" element={
              <ErrorBoundary><Suspense fallback={<PageLoader label="Loading the editor…" />}><RoomWorkspace /></Suspense></ErrorBoundary>
            } />
            <Route element={<AppLayout />}>
              <Route path="/interviews" element={<Interviews />} />
              <Route path="/interviews/new" element={<NewInterview />} />
              <Route path="/interviews/:id" element={<Interview />} />
              <Route path="/interviews/:id/report" element={<Report />} />
              <Route path="/plan" element={<Plan />} />
              <Route path="/rooms" element={<Rooms />} />
              <Route path="/history" element={<History />} />
              <Route path="/profile" element={<Profile />} />
              <Route path="/settings" element={<Settings />} />
            </Route>
            <Route path="*" element={<NotFound />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ToastProvider>
  )
}
