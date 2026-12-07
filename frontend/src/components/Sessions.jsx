import { useEffect, useState } from 'react'
import { api } from '../api'
import { formatDateTime } from '../utils'
import { EmptyState, Loading, Modal, usePrompt } from './ui'
export default function Sessions({ repo, addToast, canEdit = false }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [ask, promptDialog] = usePrompt()
  const [form, setForm] = useState({ llm_provider: 'manual', llm_model: 'coding-agent', objective: '', developer_name: '' })
  const load = () => api.sessions.list(repo.id).then(setItems).catch(e => addToast(e.message, 'error')).finally(() => setLoading(false))
  useEffect(() => { load() }, [repo.id])
  const create = async () => { if (!form.objective.trim()) return addToast('Add a short session objective', 'error'); setSaving(true); try { await api.sessions.create(repo.id, form); setOpen(false); setForm({ ...form, objective: '' }); await load(); addToast('Agent session started') } catch (e) { addToast(e.message, 'error') } finally { setSaving(false) } }
  const close = async item => { const summary = await ask({ title: 'Save handoff', label: 'Handoff summary for the next agent (optional)', defaultValue: item.summary || '', placeholder: 'What changed, what is left, and anything the next agent must know.', hint: 'This marks the session completed and records Git metadata plus a diff against the starting commit (likely secrets and excluded files are left out).', confirmLabel: 'Complete session' }); if (summary === null) return; try { await api.sessions.update(repo.id, item.id, { status: 'completed', summary, conversation_summary: summary }); await load(); addToast('Session closed and saved') } catch (e) { addToast(e.message, 'error') } }
  return <><div className="page-header"><div><h1 className="page-title">Agent sessions</h1><p className="page-subtitle">Short, structured handoffs between coding agents and work sessions. Git metadata is captured at start and finish, with a diff and any test runs the agent reported.</p></div>{canEdit && <button className="btn btn-primary" onClick={() => setOpen(true)}>＋ Start session</button>}</div>{loading ? <Loading label="Loading sessions…" /> : items.length === 0 ? <EmptyState icon="◷" title="No sessions logged" action={canEdit && <button className="btn btn-primary" onClick={() => setOpen(true)}>Start a session</button>}>{canEdit ? 'Start one now, then add a short summary before handing the work to another agent.' : 'No agent sessions have been recorded for this repository.'}</EmptyState> : <div className="table-wrap"><table><thead><tr><th>Objective</th><th>Agent</th><th>Status</th><th>Started</th>{canEdit && <th></th>}</tr></thead><tbody>{items.map(item => <tr key={item.id}><td><strong>{item.objective || 'Coding session'}</strong>{item.summary && <div className="text-muted" style={{ marginTop: 4 }}>{item.summary}</div>}{(item.starting_commit_sha || item.handoff_commit_sha) && <div className="text-muted monospace" style={{ marginTop: 5 }}>Start {item.starting_branch || 'detached'}@{item.starting_commit_sha?.slice(0, 10) || '—'} → Finish {item.handoff_branch || 'detached'}@{item.handoff_commit_sha?.slice(0, 10) || '—'}</div>}{item.handoff_changed_files?.length > 0 && <div className="text-muted" style={{ marginTop: 4 }}>Changed paths: {item.handoff_changed_files.slice(0, 8).join(', ')}{item.handoff_changed_files.length > 8 ? ` +${item.handoff_changed_files.length - 8} more` : ''}</div>}{item.git_snapshot_status && !item.git_snapshot_status.startsWith('captured') && <div className="text-muted" style={{ marginTop: 4 }}>Git snapshot: {item.git_snapshot_status}</div>}{item.handoff_working_tree_dirty && <div className="text-muted" style={{ color: 'var(--accent-amber)', marginTop: 4 }}>Working tree still had uncommitted changes at handoff.</div>}<SessionEvidence repoId={repo.id} session={item} /></td><td>{item.llm_provider} / {item.llm_model}</td><td><span className={'badge ' + (item.status === 'completed' ? 'badge-done' : 'badge-in-progress')}>{item.status}</span></td><td className="text-muted">{formatDateTime(item.created_at)}</td>{canEdit && <td>{item.status === 'active' && <button className="btn btn-ghost btn-sm" onClick={() => close(item)}>Save handoff</button>}</td>}</tr>)}</tbody></table></div>}
  {open && <Modal title="Start agent session" onClose={() => setOpen(false)}><div className="modal-body"><div className="form-group"><label className="form-label" htmlFor="session-objective">What are you working on? *</label><textarea id="session-objective" className="form-textarea" rows="3" value={form.objective} onChange={e => setForm(old => ({ ...old, objective: e.target.value }))} placeholder="Specific objective for this coding session" /></div><div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}><div className="form-group"><label className="form-label" htmlFor="session-provider">Agent / provider</label><input id="session-provider" className="form-input" value={form.llm_provider} onChange={e => setForm(old => ({ ...old, llm_provider: e.target.value }))} /></div><div className="form-group"><label className="form-label" htmlFor="session-model">Model</label><input id="session-model" className="form-input" value={form.llm_model} onChange={e => setForm(old => ({ ...old, llm_model: e.target.value }))} /></div></div><div className="form-group"><label className="form-label" htmlFor="session-developer">Developer (optional)</label><input id="session-developer" className="form-input" value={form.developer_name} onChange={e => setForm(old => ({ ...old, developer_name: e.target.value }))} /></div></div><div className="modal-footer"><button className="btn btn-ghost" onClick={() => setOpen(false)}>Cancel</button><button className="btn btn-primary" onClick={create} disabled={saving}>{saving ? 'Starting…' : 'Start session'}</button></div></Modal>}{promptDialog}</>
}


function SessionEvidence({ repoId, session }) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState(null)
  const [patch, setPatch] = useState(null)
  const [error, setError] = useState(null)
  const toggle = async () => {
    const next = !open
    setOpen(next)
    if (next && !items) {
      try { setItems((await api.sessions.artifacts(repoId, session.id)).items) } catch (e) { setError(e.message) }
    }
  }
  const showPatch = async () => {
    try {
      const full = (await api.sessions.artifacts(repoId, session.id, true)).items
      setPatch(full.find(a => a.kind === 'diff' && a.payload.patch)?.payload.patch || '')
    } catch (e) { setError(e.message) }
  }
  return <div style={{ marginTop: 6 }}>
    <button type="button" className="btn-link" aria-expanded={open} onClick={toggle}>{open ? 'Hide diff & tests' : 'Diff & tests'}</button>
    {open && <div className="evidence">
      {error ? <p className="text-muted">{error}</p> : !items ? <p className="text-muted">Loading…</p> : items.length === 0 ? <p className="text-muted">Nothing recorded yet. A diff is captured when the session is completed; agents can report test runs through the API or MCP.</p> : items.map(item => <div key={item.id} className="evidence-item">
        <div><span className={'badge ' + (item.kind === 'diff' ? 'badge-in-progress' : item.payload.outcome === 'passed' ? 'badge-done' : 'badge-blocked')}>{item.kind === 'diff' ? 'diff' : item.payload.outcome}</span> <span>{item.summary || item.payload.status}</span></div>
        {item.kind === 'diff' && item.payload.files?.length > 0 && <ul className="relations-list" style={{ marginTop: 6 }}>{item.payload.files.slice(0, 12).map(f => <li key={f.path} className="monospace">{f.untracked ? '? ' : ''}{f.path} <span className="text-muted">{f.binary ? 'binary' : f.added != null ? `+${f.added} −${f.deleted}` : 'new'}</span></li>)}</ul>}
        {item.kind === 'diff' && item.payload.commits?.length > 0 && <p className="text-muted" style={{ marginTop: 4 }}>Commits: {item.payload.commits.map(c => c.sha.slice(0, 8) + ' ' + c.subject).join(' · ')}</p>}
        {item.kind === 'diff' && item.payload.patch_omitted?.length > 0 && <p className="text-muted" style={{ marginTop: 4 }}>Patch left out for {item.payload.patch_omitted.length} file{item.payload.patch_omitted.length === 1 ? '' : 's'} (excluded, possible secret, or size limit).</p>}
        {item.kind === 'diff' && item.payload.has_patch && patch === null && <button type="button" className="btn-link" onClick={showPatch}>Show patch</button>}
        {item.kind === 'test_run' && item.payload.failed_tests?.length > 0 && <p className="text-muted monospace" style={{ marginTop: 4 }}>Failing: {item.payload.failed_tests.slice(0, 5).join(', ')}</p>}
      </div>)}
      {patch && <pre className="code-block" style={{ maxHeight: 360, marginTop: 8 }} tabIndex={0}>{patch}</pre>}
    </div>}
  </div>
}
