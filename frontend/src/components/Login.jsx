import { useState } from 'react'
import { api } from '../api'
import { BrandMark } from './ui'

const USERNAME_PATTERN = '[A-Za-z0-9][A-Za-z0-9._\\-]{2,63}'

export default function Login({ configured, signupEnabled = false, onLogin }) {
  const [mode, setMode] = useState('signin')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const signingUp = signupEnabled && mode === 'signup'
  const resetting = mode === 'reset'
  const [resetCode, setResetCode] = useState('')
  const newPassword = signingUp || resetting

  const switchMode = next => {
    setMode(next)
    setError('')
    setPassword('')
    setConfirm('')
  }

  const submit = async event => {
    event.preventDefault()
    setError('')
    if (newPassword && password !== confirm) {
      setError('Passwords do not match.')
      return
    }
    setLoading(true)
    try {
      if (signingUp) await api.auth.signup({ username, password, invite_code: inviteCode })
      else if (resetting) await api.auth.resetPassword({ username, code: resetCode, new_password: password })
      else await api.auth.login({ username, password })
      setPassword('')
      setConfirm('')
      setInviteCode('')
      setResetCode('')
      onLogin()
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const busyLabel = signingUp ? 'Creating account…' : resetting ? 'Saving password…' : 'Signing in…'
  const idleLabel = signingUp ? 'Create account' : resetting ? 'Set new password' : 'Sign in'

  return <main className="login">
    <section className="card login-card">
      <div className="sidebar-logo" style={{ padding: '0 0 20px', marginBottom: 22 }}>
        <BrandMark /><div className="brand-text">Synapse</div>
      </div>
      <h1 className="page-title" style={{ fontSize: 22 }}>{signingUp ? 'Create account' : resetting ? 'Reset password' : 'Sign in'}</h1>
      <p className="page-subtitle" style={{ marginBottom: 20 }}>
        {signingUp
          ? 'Use the invite code from your workspace operator. New accounts start with no repositories; owners can share projects with you.'
          : resetting
          ? 'Enter the one-time reset code a workspace admin gave you, then choose a new password. Other signed-in sessions are signed out.'
          : "Authenticate to access this workspace's repositories and saved context."}
      </p>
      {!configured ? <div className="card" style={{ padding: 14, borderColor: 'rgba(245,158,11,.35)' }}>
        <strong style={{ color: 'var(--accent-amber)' }}>Authentication needs setup</strong>
        <p className="text-muted" style={{ marginTop: 7, lineHeight: 1.5 }}>Set AUTH_USERNAME, AUTH_PASSWORD_HASH, and a unique SECRET_KEY in the backend environment. Generate a password verifier with <span className="monospace">python -m app.auth_cli</span>. To let people register, also set AUTH_SIGNUP_ENABLED=true and an AUTH_SIGNUP_CODE of at least 12 characters.</p>
      </div> : <form onSubmit={submit}>
        <div className="form-group">
          <label className="form-label" htmlFor="login-username">Username</label>
          <input
            id="login-username"
            className="form-input"
            autoComplete="username"
            value={username}
            onChange={event => setUsername(event.target.value)}
            required
            maxLength={signingUp ? 64 : 255}
            pattern={signingUp ? USERNAME_PATTERN : undefined}
            aria-describedby={signingUp ? 'signup-username-hint' : undefined}
          />
          {signingUp && <p id="signup-username-hint" className="form-hint">3–64 characters: letters, digits, “.”, “_” or “-”. Stored in lowercase.</p>}
        </div>
        <div className="form-group">
          <label className="form-label" htmlFor="login-password">{resetting ? 'New password' : 'Password'}</label>
          <input
            id="login-password"
            className="form-input"
            type="password"
            autoComplete={newPassword ? 'new-password' : 'current-password'}
            value={password}
            onChange={event => setPassword(event.target.value)}
            required
            minLength={newPassword ? 12 : undefined}
            maxLength="1024"
            aria-describedby={newPassword ? 'signup-password-hint' : undefined}
          />
          {newPassword && <p id="signup-password-hint" className="form-hint">At least 12 characters.</p>}
        </div>
        {newPassword && <div className="form-group">
          <label className="form-label" htmlFor="signup-confirm">Confirm password</label>
          <input id="signup-confirm" className="form-input" type="password" autoComplete="new-password" value={confirm} onChange={event => setConfirm(event.target.value)} required minLength={12} maxLength="1024" />
        </div>}
        {resetting && <div className="form-group">
          <label className="form-label" htmlFor="reset-code">Reset code</label>
          <input id="reset-code" className="form-input" type="password" autoComplete="one-time-code" value={resetCode} onChange={event => setResetCode(event.target.value)} required maxLength="256" />
        </div>}
        {signingUp && <>
          <div className="form-group">
            <label className="form-label" htmlFor="signup-invite">Invite code</label>
            <input id="signup-invite" className="form-input" type="password" autoComplete="off" value={inviteCode} onChange={event => setInviteCode(event.target.value)} required maxLength="1024" />
          </div>
        </>}
        {error && <p role="alert" className="text-muted" style={{ color: 'var(--accent-red)', marginBottom: 14 }}>{error}</p>}
        <button className="btn btn-primary" type="submit" disabled={loading} style={{ width: '100%', justifyContent: 'center' }}>{loading ? busyLabel : idleLabel}</button>
        {mode !== 'signin' ? <p className="text-muted" style={{ marginTop: 16, textAlign: 'center' }}>
          {signingUp ? 'Already have an account? ' : ''}
          <button type="button" className="btn-link" onClick={() => switchMode('signin')}>{signingUp ? 'Sign in' : 'Back to sign in'}</button>
        </p> : <p className="text-muted" style={{ marginTop: 16, textAlign: 'center' }}>
          {signupEnabled && <>New to this workspace? <button type="button" className="btn-link" onClick={() => switchMode('signup')}>Create an account</button><br /></>}
          <button type="button" className="btn-link" onClick={() => switchMode('reset')}>Have a reset code?</button>
        </p>}
      </form>}
    </section>
  </main>
}
