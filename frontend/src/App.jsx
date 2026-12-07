import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from './api'
import Repositories from './components/Repositories'
import Tasks from './components/Tasks'
import Memory from './components/Memory'
import Decisions from './components/Decisions'
import Sessions from './components/Sessions'
import Context from './components/Context'
import Evaluations from './components/Evaluations'
import Audit from './components/Audit'
import Members from './components/Members'
import Account from './components/Account'
import Toast from './components/Toast'
import Login from './components/Login'
import ContextGraph from './components/graph/ContextGraph'
import { BrandMark, EmptyState, ErrorState, Icon, Loading } from './components/ui'
import { overviewRecords } from './lib/graphLayout'
import { formatDateTime, useToast } from './utils'

const navigation = [
  { id: 'overview', icon: 'overview', label: 'Overview' },
  { id: 'context', icon: 'context', label: 'Agent handoff' },
  { id: 'memory', icon: 'memory', label: 'Project memory' },
  { id: 'tasks', icon: 'tasks', label: 'Tasks' },
  { id: 'decisions', icon: 'decisions', label: 'Decisions' },
  { id: 'sessions', icon: 'sessions', label: 'Agent sessions' },
  { id: 'evaluations', icon: 'evaluations', label: 'Evaluations' },
  { id: 'audit', icon: 'audit', label: 'Audit trail', ownerOnly: true },
  { id: 'members', icon: 'members', label: 'Members' },
]

export default function App() {
  const [repo, setRepo] = useState(null)
  const [repoRole, setRepoRole] = useState(null)
  const [page, setPage] = useState('repositories')
  const [health, setHealth] = useState('checking')
  const [authReady, setAuthReady] = useState(false)
  const [authEnabled, setAuthEnabled] = useState(false)
  const [authConfigured, setAuthConfigured] = useState(false)
  const [signupEnabled, setSignupEnabled] = useState(false)
  const [authenticated, setAuthenticated] = useState(false)
  const { toasts, addToast } = useToast()

  useEffect(() => {
    const unauthorized = () => setAuthenticated(false)
    window.addEventListener('synapse:unauthorized', unauthorized)
    Promise.all([api.auth.status(), api.health()])
      .then(([authStatus]) => {
        setAuthEnabled(authStatus.enabled)
        setAuthConfigured(authStatus.configured)
        setSignupEnabled(Boolean(authStatus.signup_enabled))
        setAuthenticated(!authStatus.enabled || Boolean(api.auth.token()))
        setHealth('online')
      })
      .catch(() => {
        setHealth('offline')
        setAuthenticated(true)
      })
      .finally(() => setAuthReady(true))
    return () => window.removeEventListener('synapse:unauthorized', unauthorized)
  }, [])

  // Move focus to the page heading on navigation so keyboard and screen-reader
  // users land on the new content.
  useEffect(() => {
    if (!authReady) return
    const heading = document.querySelector('#content h1')
    heading?.setAttribute('tabindex', '-1')
    heading?.focus({ preventScroll: true })
    document.getElementById('content')?.scrollTo?.(0, 0)
  }, [page, repo?.id, authReady])

  const navigate = useCallback(next => setPage(next), [])
  const selectRepo = value => {
    setRepo(value)
    setRepoRole('loading')
    setPage('overview')
    api.members.list(value.id)
      .then(result => setRepoRole(result.current_role))
      .catch(error => { setRepo(null); setRepoRole(null); setPage('repositories'); addToast(error.message, 'error') })
  }
  const leaveRepo = () => { setRepo(null); setRepoRole(null); setPage('repositories') }
  const signOut = () => { api.auth.logout(); setAuthenticated(false); leaveRepo() }

  if (!authReady) return <div className="boot"><Loading label="Connecting to Synapse…" /></div>
  if (authEnabled && !authenticated) {
    return <Login configured={authConfigured} signupEnabled={signupEnabled} onLogin={() => setAuthenticated(true)} />
  }

  const visibleNav = navigation.filter(item => !item.ownerOnly || repoRole === 'owner')
  const canEdit = repoRole === 'owner' || repoRole === 'editor'
  const renderPage = () => {
    if (page === 'repositories') return <Repositories onSelect={selectRepo} />
    if (page === 'account' && authEnabled) return <Account addToast={addToast} onSignedOut={signOut} />
    if (!repo) return <EmptyState icon={<Icon name="repositories" size={28} />} title="Choose a repository first" action={<button className="btn btn-primary" onClick={() => setPage('repositories')}>Browse repositories</button>}>Open a repository to work with its context.</EmptyState>
    if (repoRole === 'loading') return <Loading label="Checking project access…" />
    if (page === 'overview') return <Overview repo={repo} onNavigate={navigate} nav={visibleNav} />
    if (page === 'tasks') return <Tasks key={repo.id} repo={repo} canEdit={canEdit} />
    if (page === 'memory') return <Memory key={repo.id} repo={repo} addToast={addToast} canEdit={canEdit} />
    if (page === 'decisions') return <Decisions key={repo.id} repo={repo} addToast={addToast} canEdit={canEdit} />
    if (page === 'sessions') return <Sessions key={repo.id} repo={repo} addToast={addToast} canEdit={canEdit} />
    if (page === 'context') return <Context key={repo.id} repo={repo} addToast={addToast} canEdit={canEdit} />
    if (page === 'evaluations') return <Evaluations key={repo.id} repo={repo} addToast={addToast} canEdit={canEdit} />
    if (page === 'audit' && repoRole === 'owner') return <Audit key={repo.id} repo={repo} addToast={addToast} />
    if (page === 'members') return <Members key={repo.id} repo={repo} addToast={addToast} />
    return null
  }
  const navButton = item => <button key={item.id} type="button" className={'nav-item' + (page === item.id ? ' active' : '')} aria-current={page === item.id ? 'page' : undefined} title={item.label} onClick={() => setPage(item.id)}><Icon name={item.icon} /><span className="nav-label">{item.label}</span></button>

  return <div className="layout">
    <a className="skip-link" href="#content">Skip to content</a>
    <aside className="sidebar" aria-label="Primary">
      <div className="brand"><BrandMark /><div className="brand-text">Synapse</div></div>
      <nav className="sidebar-nav" aria-label="Workspace">
        <div className="nav-section-label">Workspace</div>
        {navButton({ id: 'repositories', icon: 'repositories', label: 'Repositories' })}
        {authEnabled && navButton({ id: 'account', icon: 'account', label: 'Account' })}
        {repo && <>
          <div className="nav-section-label nav-repo" title={repo.name}>{repo.name}</div>
          {visibleNav.map(navButton)}
        </>}
      </nav>
      <div className="sidebar-footer" role="status"><span className={'status-dot ' + (health === 'online' ? 'active' : health === 'offline' ? 'inactive' : 'idle')} aria-hidden="true" /><div className="user-info"><div className="user-name">API {health}</div><div className="user-role">Local workspace</div></div></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div className="topbar-text">
          <div className="topbar-eyebrow">{repo ? 'Repository' : 'Workspace'}</div>
          <div className="topbar-title">{repo?.name || (page === 'account' ? 'Account' : 'Repositories')}</div>
          <div className="topbar-sub">{repo ? <>{repoRole && repoRole !== 'loading' && <span className={'role-pill role-' + repoRole}>{repoRole}</span>}<span className="monospace truncate">{repo.local_path}</span></> : 'Persistent memory for coding agents'}</div>
        </div>
        <div className="topbar-actions">{repo && <button className="btn btn-ghost btn-sm" onClick={leaveRepo}>Switch repository</button>}{authEnabled && <button className="btn btn-ghost btn-sm" onClick={signOut}>Sign out</button>}</div>
      </header>
      <section className="content" id="content">{renderPage()}</section>
    </main>
    <Toast toasts={toasts} />
  </div>
}

function Overview({ repo, onNavigate, nav }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const load = useCallback(() => {
    setError(null)
    setData(null)
    Promise.all([
      api.tasks.list(repo.id),
      api.decisions.list(repo.id),
      api.sessions.list(repo.id),
      api.memory.get(repo.id),
      api.memory.facts(repo.id, false).catch(() => []),
    ])
      .then(([tasks, decisions, sessions, memory, facts]) => setData({ tasks, decisions, sessions, memory, facts }))
      .catch(err => setError(err.message))
  }, [repo.id])
  useEffect(() => { load() }, [load])
  const records = useMemo(() => (data ? overviewRecords(data) : []), [data])

  if (error) return <ErrorState title="Couldn't load this project" message={error} onRetry={load} />
  if (!data) return <Loading label="Loading project context…" rows={4} />

  const active = data.tasks.filter(t => t.status === 'active').length
  const blocked = data.tasks.filter(t => t.status === 'blocked').length
  const accepted = data.decisions.filter(d => d.status === 'accepted').length
  const lastSession = [...data.sessions].sort((a, b) => new Date(b.updated_at) - new Date(a.updated_at))[0]
  const stats = [
    { label: 'Active tasks', value: active, detail: blocked ? `${blocked} blocked` : `${data.tasks.length} tracked`, page: 'tasks' },
    { label: 'Accepted decisions', value: accepted, detail: `${data.decisions.length} recorded`, page: 'decisions' },
    { label: 'Handoff-ready facts', value: data.facts.length, detail: 'clear, current, not superseded', page: 'memory' },
    { label: 'Agent sessions', value: data.sessions.length, detail: lastSession ? `last ${formatDateTime(lastSession.updated_at)}` : 'none yet', page: 'sessions' },
  ]

  return <>
    <div className="page-header">
      <div><p className="eyebrow">Overview</p><h1 className="page-title">{repo.name}</h1><p className="page-subtitle">What the next agent will inherit from this project, and how it connects.</p></div>
      <button className="btn btn-primary" onClick={() => onNavigate('context')}>Build agent handoff <span aria-hidden="true">→</span></button>
    </div>
    <div className="overview-grid">
      <section className="panel overview-graph" aria-labelledby="graph-title">
        <div className="panel-head"><h2 id="graph-title" className="panel-title">Context map</h2><span className="text-muted">Each cluster is a kind of saved context; dim nodes are done, proposed, or excluded from handoffs.</span></div>
        <ContextGraph projectName={repo.name} records={records} caption={`Saved context for ${repo.name}`} />
      </section>
      <div className="overview-side">
        <ul className="stat-list">
          {stats.map(stat => <li key={stat.label}><button type="button" className="stat-card" onClick={() => onNavigate(stat.page)}><span className="stat-value">{stat.value}</span><span className="stat-label">{stat.label}</span><span className="stat-detail">{stat.detail}</span></button></li>)}
        </ul>
        <section className="panel">
          <h2 className="panel-title">Project memory</h2>
          {data.memory?.project_goal
            ? <p className="prose-clamp">{data.memory.project_goal}</p>
            : <p className="text-muted">No project goal recorded yet. Agents start with less context until it is.</p>}
          <button className="btn btn-ghost btn-sm" style={{ marginTop: 12 }} onClick={() => onNavigate('memory')}>{data.memory?.project_goal ? 'Review memory' : 'Add project memory'}</button>
        </section>
      </div>
    </div>
    <section className="panel" style={{ marginTop: 18 }}>
      <h2 className="panel-title">How the handoff works</h2>
      <p className="page-subtitle" style={{ maxWidth: '72ch' }}>Record decisions, task status, and short session summaries once. The context endpoint assembles a task-specific, token-budgeted Markdown packet that works with any coding agent. Jev can optionally rank memories; a local relevance ranking is used when no TypeSafe key is configured.</p>
      <div className="quick-links">{nav.filter(item => item.id !== 'overview').map(item => <button key={item.id} className="btn btn-ghost btn-sm" onClick={() => onNavigate(item.id)}><Icon name={item.icon} size={16} />{item.label}</button>)}</div>
    </section>
  </>
}
