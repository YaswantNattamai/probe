import type { ReactNode } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from './lib/auth'
import { ThemeToggle } from './lib/theme'
import History from './pages/History'
import Interview from './pages/Interview'
import Interviews from './pages/Interviews'
import Login from './pages/Login'
import NewInterview from './pages/NewInterview'
import Profile from './pages/Profile'
import Report, { SharedReport } from './pages/Report'

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return null
  return user ? <>{children}</> : <Navigate to="/login" replace />
}

function Nav() {
  const { user, logout } = useAuth()
  if (!user) {
    return (
      <div className="mx-auto flex max-w-4xl justify-end px-4 pt-4">
        <ThemeToggle />
      </div>
    )
  }
  const link = ({ isActive }: { isActive: boolean }) =>
    `text-sm ${isActive ? 'font-semibold text-indigo-700 dark:text-indigo-300' : 'text-slate-600 dark:text-slate-400'}`
  return (
    <header className="border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900">
      <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
        <span className="font-semibold">Probe</span>
        <nav className="flex items-center gap-5">
          <NavLink to="/profile" className={link}>Profile</NavLink>
          <NavLink to="/interviews" end className={link}>Interviews</NavLink>
          <NavLink to="/interviews/new" className={link}>New interview</NavLink>
          <NavLink to="/history" className={link}>Progress</NavLink>
          <ThemeToggle />
          <button className="text-sm text-slate-500 dark:text-slate-400" onClick={logout}>Log out</button>
        </nav>
      </div>
    </header>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Nav />
        <main className="mx-auto max-w-4xl px-4 py-6">
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/profile" element={<Protected><Profile /></Protected>} />
            <Route path="/interviews" element={<Protected><Interviews /></Protected>} />
            <Route path="/interviews/new" element={<Protected><NewInterview /></Protected>} />
            <Route path="/interviews/:id" element={<Protected><Interview /></Protected>} />
            <Route path="/interviews/:id/report" element={<Protected><Report /></Protected>} />
            <Route path="/history" element={<Protected><History /></Protected>} />
            <Route path="/shared/:token" element={<SharedReport />} />
            <Route path="*" element={<Navigate to="/profile" replace />} />
          </Routes>
        </main>
      </BrowserRouter>
    </AuthProvider>
  )
}
