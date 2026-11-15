import { useState } from 'react'
import { IconTrash } from '../icons'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { ThemeSelect } from '../lib/theme'
import { Avatar, Button, Card, Dialog, Field, Input, PageHeader, SectionTitle, useTitle, useToast } from '../ui'

export default function Settings() {
  useTitle('Settings')
  const { user } = useAuth()
  const toast = useToast()
  const [confirm, setConfirm] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)

  async function deleteAccount() {
    setBusy(true)
    try {
      await api('DELETE', '/me')
      window.location.assign('/') // full reload: clears every in-memory trace of the account
    } catch (e) {
      toast('error', (e as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader title="Settings" description="Manage your account and preferences." />
      <div className="space-y-6">
        <Card>
          <SectionTitle title="Account" />
          <div className="flex items-center gap-4">
            <Avatar name={user?.email ?? '?'} size={48} />
            <div>
              <p className="font-medium">{user?.email}</p>
              <p className="text-sm text-slate-500 dark:text-slate-400">Signed in with email and password</p>
            </div>
          </div>
        </Card>

        <Card>
          <SectionTitle title="Appearance" description="System follows your device's light or dark setting." />
          <div className="max-w-sm"><ThemeSelect /></div>
        </Card>

        <Card className="border-red-200 dark:border-red-900/60">
          <SectionTitle title="Delete account"
            description="Permanently deletes your resume, profile, interviews, transcripts, reports and practice attempts. This can't be undone." />
          <Button variant="danger" onClick={() => setConfirm(true)}><IconTrash size={16} />Delete my account</Button>
        </Card>
      </div>

      <Dialog open={confirm} onClose={() => { setConfirm(false); setTyped('') }} title="Delete your account?"
        footer={<>
          <Button variant="secondary" onClick={() => { setConfirm(false); setTyped('') }}>Cancel</Button>
          <Button variant="danger-solid" loading={busy} disabled={typed !== 'DELETE'} onClick={deleteAccount}>
            Delete permanently
          </Button>
        </>}>
        <div className="space-y-4">
          <p>Everything in your account will be deleted immediately, including shared report links.</p>
          <Field label='Type "DELETE" to confirm'>
            <Input value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" aria-label="Type DELETE to confirm" />
          </Field>
        </div>
      </Dialog>
    </div>
  )
}
