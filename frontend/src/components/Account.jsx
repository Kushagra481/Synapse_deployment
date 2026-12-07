import { useEffect, useState } from 'react'
import { api } from '../api'
import { Loading, Modal, useConfirm } from './ui'
import { formatDateTime } from '../utils'

function OneTimeCode({ title, code, detail, onClose }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(code); setCopied(true) } catch { setCopied(false) }
  }
  return <Modal title={title} onClose={onClose}>
    <p className="text-muted" style={{ marginBottom: 12, lineHeight: 1.5 }}>{detail} It is shown only once; Synapse stores just a hash.</p>
    <div className="code-reveal monospace">{code}</div>
    <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 16 }}>
      <button className="btn btn-ghost" onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>
      <button className="btn btn-primary" onClick={onClose}>Done</button>
    </div>
  </Modal>
}

function PasswordForm({ addToast }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [saving, setSaving] = useState(false)
  const submit = async event => {
    event.preventDefault()
    if (next !== confirm) { addToast('New passwords do not match.', 'error'); return }
    setSaving(true)
    try {
      await api.auth.changePassword({ current_password: current, new_password: next })
      setCurrent(''); setNext(''); setConfirm('')
      addToast('Password changed. Other sessions were signed out.')
    } catch (error) {
      addToast(error.message, 'error')
    } finally {
      setSaving(false)
    }
  }
  return <form onSubmit={submit}>
    <div className="form-group">
      <label className="form-label" htmlFor="pw-current">Current password</label>
      <input id="pw-current" className="form-input" type="password" autoComplete="current-password" value={current} onChange={e => setCurrent(e.target.value)} required maxLength="1024" />
    </div>
    <div className="form-group">
      <label className="form-label" htmlFor="pw-new">New password</label>
      <input id="pw-new" className="form-input" type="password" autoComplete="new-password" value={next} onChange={e => setNext(e.target.value)} required minLength={12} maxLength="1024" aria-describedby="pw-hint" />
      <p id="pw-hint" className="form-hint">At least 12 characters.</p>
    </div>
    <div className="form-group">
      <label className="form-label" htmlFor="pw-confirm">Confirm new password</label>
      <input id="pw-confirm" className="form-input" type="password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} required minLength={12} maxLength="1024" />
    </div>
    <button className="btn btn-primary" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Change password'}</button>
  </form>
}

const policyLabels = {
  audit_events: 'Audit events',
  deleted_memory_facts: 'Deleted memory facts',
  session_artifacts: 'Session diffs and test runs',
  index_jobs: 'Indexing job history',
  invitations: 'Expired invitations',
  password_resets: 'Expired reset codes',
  orphaned_clones: 'Clones of deleted repositories',
}

function RetentionPanel({ addToast }) {
  const [status, setStatus] = useState(null)
  const [running, setRunning] = useState(false)
  const [confirm, confirmDialog] = useConfirm()
  const load = () => api.admin.retention().then(setStatus).catch(error => addToast(error.message, 'error'))
  useEffect(() => { load() }, [])
  const due = status ? Object.values(status.preview).reduce((sum, item) => sum + (item.matched || 0), 0) : 0
  const runNow = async () => {
    if (!await confirm({ title: 'Apply retention now?', message: `${due} item${due === 1 ? '' : 's'} past the configured windows will be permanently deleted.`, detail: 'This cannot be undone.', confirmLabel: 'Delete permanently', danger: true })) return
    setRunning(true)
    try {
      const result = await api.admin.runRetention({ dry_run: false })
      const total = Object.values(result.results).reduce((sum, item) => sum + (item.deleted || 0), 0)
      addToast(`Retention applied: ${total} item${total === 1 ? '' : 's'} deleted`)
      await load()
    } catch (error) { addToast(error.message, 'error') } finally { setRunning(false) }
  }
  if (!status) return null
  return <div className="card" style={{ padding: 20, marginTop: 18 }}>
    <h2 style={{ fontSize: 16, marginBottom: 4 }}>Data retention</h2>
    <p className="text-muted" style={{ marginBottom: 14 }}>Windows are set with RETENTION_* variables on the server; 0 keeps data forever. {status.automatic ? `Applied automatically every ${status.interval_hours} h.` : 'No automatic deletion is configured.'}</p>
    <div className="table-wrap"><table className="data-table">
      <thead><tr><th>Data</th><th>Window</th><th>Due for deletion</th></tr></thead>
      <tbody>{status.policies.map(policy => <tr key={policy.key}>
        <td title={policy.description}>{policyLabels[policy.key] || policy.key}</td>
        <td>{policy.enabled ? `${policy.days} days` : <span className="text-muted">Keep forever</span>}</td>
        <td>{status.preview[policy.key]?.matched ?? 0}</td>
      </tr>)}
      <tr><td>{policyLabels.orphaned_clones}</td><td><span className="text-muted">Always</span></td><td>{status.preview.orphaned_clones?.matched ?? 0}</td></tr>
      </tbody>
    </table></div>
    <button className="btn btn-danger" style={{ marginTop: 14 }} disabled={running || due === 0} onClick={runNow}>{running ? 'Deleting…' : 'Apply retention now'}</button>
    {confirmDialog}
  </div>
}

function AdminPanel({ me, addToast }) {
  const [accounts, setAccounts] = useState(null)
  const [invitations, setInvitations] = useState([])
  const [reveal, setReveal] = useState(null)
  const [hours, setHours] = useState(72)
  const [uses, setUses] = useState(1)
  const [note, setNote] = useState('')
  const [confirm, confirmDialog] = useConfirm()

  const load = async () => {
    try {
      const [a, i] = await Promise.all([api.admin.accounts(), api.admin.invitations()])
      setAccounts(a.accounts || [])
      setInvitations(i.invitations || [])
    } catch (error) {
      addToast(error.message, 'error')
      setAccounts([])
    }
  }
  useEffect(() => { load() }, [])

  const run = async (action, message) => {
    try { await action(); await load(); if (message) addToast(message) } catch (error) { addToast(error.message, 'error') }
  }
  const deactivate = async account => {
    if (!await confirm({ title: 'Deactivate account?', message: `${account.username} will be signed out and unable to sign in.`, detail: 'Their repositories and memberships are kept. You can reactivate the account later.', confirmLabel: 'Deactivate', danger: true })) return
    run(() => api.admin.deactivate(account.username), 'Account deactivated')
  }
  const erase = async account => {
    if (!await confirm({ title: 'Erase account permanently?', message: `${account.username}'s account, project memberships and reset codes will be deleted, and their name in the audit trail replaced with a pseudonym.`, detail: 'This cannot be undone. Accounts that still own repositories cannot be erased.', confirmLabel: 'Erase account', danger: true })) return
    run(() => api.admin.erase(account.username), 'Account erased')
  }
  const issueReset = async account => {
    try {
      const result = await api.admin.resetCode(account.username)
      setReveal({ title: `Reset code for ${result.username}`, code: result.code, detail: `Give this to ${result.username}. It expires ${formatDateTime(result.expires_at)} and replaces any earlier code.` })
    } catch (error) { addToast(error.message, 'error') }
  }
  const invite = async event => {
    event.preventDefault()
    try {
      const result = await api.admin.createInvitation({ expires_in_hours: Number(hours), max_uses: Number(uses), note: note.trim() || null })
      setNote('')
      await load()
      setReveal({ title: 'Invitation code', code: result.code, detail: `Valid for ${result.max_uses} signup${result.max_uses === 1 ? '' : 's'} until ${formatDateTime(result.expires_at)}.` })
    } catch (error) { addToast(error.message, 'error') }
  }

  if (accounts === null) return <Loading label="Loading accounts…" />
  return <>
    <div className="card" style={{ padding: 20, marginBottom: 18 }}>
      <h2 style={{ fontSize: 16, marginBottom: 4 }}>Accounts</h2>
      <p className="text-muted" style={{ marginBottom: 14 }}>Accounts from the server environment are managed there. Signed-up accounts can be deactivated or given a one-time reset code.</p>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Account</th><th>Source</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody>{accounts.map(account => <tr key={account.source + account.username}>
          <td>{account.username}{account.is_admin && <span className="role-pill role-owner" style={{ marginLeft: 8 }}>admin</span>}</td>
          <td>{account.source === 'environment' ? 'Server config' : 'Signed up'}</td>
          <td>{account.is_active ? 'Active' : 'Deactivated'}</td>
          <td>{account.source === 'signup' && account.username !== me.username && <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {account.is_active
              ? <><button className="btn btn-ghost btn-sm" onClick={() => issueReset(account)}>Reset code</button><button className="btn btn-danger btn-sm" onClick={() => deactivate(account)}>Deactivate</button></>
              : <><button className="btn btn-ghost btn-sm" onClick={() => run(() => api.admin.activate(account.username), 'Account reactivated')}>Reactivate</button><button className="btn btn-danger btn-sm" onClick={() => erase(account)}>Erase</button></>}
          </div>}</td>
        </tr>)}</tbody>
      </table></div>
    </div>

    <div className="card" style={{ padding: 20 }}>
      <h2 style={{ fontSize: 16, marginBottom: 4 }}>Invitations</h2>
      <p className="text-muted" style={{ marginBottom: 14 }}>An invitation lets someone create an account even when shared-code signup is off.</p>
      <form onSubmit={invite} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 12, alignItems: 'end', marginBottom: 16 }}>
        <div className="form-group" style={{ marginBottom: 0 }}>
          <label className="form-label" htmlFor="inv-hours">Expires in (hours)</label>
          <input id="inv-hours" className="form-input" type="number" min="1" max="720" value={hours} onChange={e => setHours(e.target.value)} required />
        </div>
        <div className="form-group" style={{ marginBottom: 0 }}>
          <label className="form-label" htmlFor="inv-uses">Uses</label>
          <input id="inv-uses" className="form-input" type="number" min="1" max="100" value={uses} onChange={e => setUses(e.target.value)} required />
        </div>
        <div className="form-group" style={{ marginBottom: 0 }}>
          <label className="form-label" htmlFor="inv-note">Note (optional)</label>
          <input id="inv-note" className="form-input" value={note} onChange={e => setNote(e.target.value)} maxLength={255} placeholder="Who it's for" />
        </div>
        <button className="btn btn-primary" type="submit">Create invitation</button>
      </form>
      {invitations.length === 0 ? <p className="text-muted">No invitations yet.</p> : <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Note</th><th>State</th><th>Used</th><th>Expires</th><th /></tr></thead>
        <tbody>{invitations.map(inv => <tr key={inv.id}>
          <td>{inv.note || <span className="text-muted">—</span>}</td>
          <td>{inv.state}</td>
          <td>{inv.use_count}/{inv.max_uses}{inv.last_used_by && <span className="text-muted"> · {inv.last_used_by}</span>}</td>
          <td>{formatDateTime(inv.expires_at)}</td>
          <td>{inv.state === 'active' && <button className="btn btn-danger btn-sm" onClick={() => run(() => api.admin.revokeInvitation(inv.id), 'Invitation revoked')}>Revoke</button>}</td>
        </tr>)}</tbody>
      </table></div>}
    </div>
    <RetentionPanel addToast={addToast} />
    {reveal && <OneTimeCode {...reveal} onClose={() => setReveal(null)} />}
    {confirmDialog}
  </>
}

export default function Account({ addToast, onSignedOut }) {
  const [me, setMe] = useState(null)
  const [confirm, confirmDialog] = useConfirm()
  useEffect(() => { api.auth.me().then(setMe).catch(error => addToast(error.message, 'error')) }, [])

  const logoutAll = async () => {
    if (!await confirm({ title: 'Sign out everywhere?', message: 'Every session for this account, including this one, will need to sign in again.', confirmLabel: 'Sign out everywhere', danger: true })) return
    try { await api.auth.logoutAll() } catch (error) { addToast(error.message, 'error'); return }
    onSignedOut()
  }

  if (!me) return <Loading label="Loading account…" />
  return <>
    <div className="page-header"><div>
      <h1 className="page-title">Account</h1>
      <p className="page-subtitle">Signed in as <strong>{me.username}</strong>{me.account_type === 'environment' ? ' (configured on the server)' : ''}.</p>
    </div></div>
    <div className="card" style={{ padding: 20, marginBottom: 18, maxWidth: 520 }}>
      <h2 style={{ fontSize: 16, marginBottom: 14 }}>Password</h2>
      {me.can_change_password
        ? <PasswordForm addToast={addToast} />
        : <p className="text-muted">This account's password is set in the server environment, so it can't be changed here.</p>}
    </div>
    <div className="card" style={{ padding: 20, marginBottom: 18, maxWidth: 520 }}>
      <h2 style={{ fontSize: 16, marginBottom: 6 }}>Sessions</h2>
      <p className="text-muted" style={{ marginBottom: 14 }}>Revoke every token issued for this account, for example after using a shared computer.</p>
      <button className="btn btn-danger" onClick={logoutAll}>Sign out everywhere</button>
    </div>
    {me.is_admin && <AdminPanel me={me} addToast={addToast} />}
    {confirmDialog}
  </>
}
