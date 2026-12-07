import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import ContextGraph from './graph/ContextGraph'
import { handoffRecords } from '../lib/graphLayout'

export default function Context({ repo, addToast, canEdit = false }) {
  const [task, setTask] = useState('')
  const [budget, setBudget] = useState(4000)
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [index, setIndex] = useState(null)
  const [indexing, setIndexing] = useState(false)
  const [query, setQuery] = useState('')
  const [searchProfile, setSearchProfile] = useState('hybrid')
  const [searchResults, setSearchResults] = useState(null)
  const [searching, setSearching] = useState(false)
  const records = useMemo(() => handoffRecords(result), [result])

  const refreshIndex = async () => {
    try {
      setIndex(await api.repos.index(repo.id))
    } catch (error) {
      addToast(error.message, 'error')
    }
  }

  const [job, setJob] = useState(null)
  const pollRef = useRef(null)
  const stopPolling = () => { if (pollRef.current) { clearTimeout(pollRef.current); pollRef.current = null } }

  const follow = jobId => {
    stopPolling()
    const tick = async () => {
      try {
        const current = await api.repos.indexJob(repo.id, jobId)
        setJob(current)
        if (current.status === 'completed' || current.status === 'failed') {
          setIndexing(false)
          await refreshIndex()
          if (current.status === 'completed') addToast(`Indexed ${current.result?.file_count ?? 0} files and ${current.result?.symbol_count ?? 0} symbols`)
          else addToast(current.error || 'Indexing failed', 'error')
          return
        }
        pollRef.current = setTimeout(tick, 1000)
      } catch (error) {
        setIndexing(false)
        addToast(error.message, 'error')
      }
    }
    setIndexing(true)
    tick()
  }

  useEffect(() => {
    refreshIndex()
    setJob(null)
    api.repos.indexJobs(repo.id, 1)
      .then(({ items }) => { const latest = items?.[0]; if (latest && (latest.status === 'queued' || latest.status === 'running')) follow(latest.id) })
      .catch(() => {})
    return stopPolling
  }, [repo.id])

  const ingest = async (fullReindex = false, pull = false) => {
    setIndexing(true)
    try {
      const started = await api.repos.startIndexJob(repo.id, { fullReindex, pull })
      setJob(started)
      follow(started.id)
    } catch (error) {
      setIndexing(false)
      addToast(error.message, 'error')
    }
  }

  const pullLatest = () => ingest(false, true)

  const search = async () => {
    if (query.trim().length < 2) return addToast('Enter at least two characters to search', 'error')
    setSearching(true)
    try {
      setSearchResults(await api.repos.search(repo.id, query.trim(), 20, searchProfile))
    } catch (error) {
      addToast(error.message, 'error')
    } finally {
      setSearching(false)
    }
  }

  const generate = async () => {
    setLoading(true)
    try {
      setResult(await api.context(repo.id, { task, max_tokens: Number(budget) }))
    } catch (error) {
      addToast(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(result.text)
      addToast('Handoff copied')
    } catch {
      addToast('Clipboard permission was denied', 'error')
    }
  }

  const download = () => {
    const url = URL.createObjectURL(new Blob([result.text], { type: 'text/markdown' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = repo.name.toLowerCase().replace(/[^a-z0-9]+/g, '-') + '-handoff.md'
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return <>
    <div className="page-header">
      <div>
        <p className="eyebrow">Agent handoff</p>
        <h1 className="page-title">Repository context</h1>
        <p className="page-subtitle">Index code, search symbols, and build a task-specific agent handoff.</p>
      </div>
    </div>

    <section className="card" style={{ padding: 22, marginBottom: 18 }}>
      <div className="page-header" style={{ marginBottom: 12 }}>
        <div>
          <h2 style={{ fontSize: 16 }}>Code index</h2>
          <p className="page-subtitle">
            {index?.file_count
              ? `${index.file_count} files · ${index.symbol_count} symbols · ${index.import_count || 0} imports · ${index.ingestion_status}`
              : `Index status: ${index?.ingestion_status || 'checking…'}`}
          </p>
        </div>
        {canEdit && <div className="page-header-actions">
          <button className="btn btn-primary" onClick={() => ingest(false)} disabled={indexing}>
            {indexing ? 'Indexing…' : index?.file_count ? 'Refresh index' : 'Index repository'}
          </button>
          {repo.remote_url && <button className="btn btn-ghost" onClick={pullLatest} disabled={indexing}>
            Pull latest
          </button>}
          <button className="btn btn-ghost" onClick={() => ingest(true)} disabled={indexing}>
            Full re-index
          </button>
        </div>}
      </div>
      {job && (job.status === 'queued' || job.status === 'running') && <JobProgress job={job} />}
      {index?.indexed_commit_sha && <p className="text-muted">Indexed commit: <span className="monospace">{index.indexed_commit_sha.slice(0, 12)}</span> · {index.indexed_at ? new Date(index.indexed_at).toLocaleString() : ''}</p>}
      {index && <p className="text-muted" style={{ marginTop: 6 }}>Embeddings: {index.embedding_status || 'not configured'} ({index.embedding_count || 0}) · Graph sync: {index.graph_sync_status || 'pending'}</p>}
      {index?.working_tree_dirty && <p className="text-muted" style={{ color: 'var(--accent-amber)', marginTop: 6 }}>The working tree had local changes when this snapshot was indexed.</p>}
      {index?.skipped_count > 0 && <p className="text-muted" style={{ marginTop: 6 }}>{index.skipped_count} files were skipped by safety, size, binary, or ignore rules.</p>}
      {index?.ingestion_error && <p className="text-muted" style={{ color: 'var(--accent-red)', marginTop: 6 }}>{index.ingestion_error}</p>}
      <p className="text-muted" style={{ marginTop: 8 }}>Indexing is read-only, respects Git ignore rules, and excludes likely secrets and generated files.</p>
    </section>

    <section className="card" style={{ padding: 22, marginBottom: 18 }}>
      <h2 style={{ fontSize: 16, marginBottom: 12 }}>Search indexed code</h2>
      <div className="page-header-actions" style={{ justifyContent: 'flex-start' }}>
        <input
          className="form-input"
          aria-label="Search indexed code"
          placeholder="e.g. authentication middleware"
          value={query}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => event.key === 'Enter' && search()}
        />
        <select className="form-input" aria-label="Retrieval profile" value={searchProfile} onChange={event => setSearchProfile(event.target.value)} style={{ width: 170 }}>
          <option value="hybrid">Hybrid retrieval</option>
          <option value="lexical">Lexical baseline</option>
          <option value="jev">Jev rerank (opt-in)</option>
        </select>
        <button className="btn btn-ghost" onClick={search} disabled={searching}>
          {searching ? 'Searching…' : 'Search'}
        </button>
      </div>
      {searchProfile === 'jev' && <p className="text-muted" style={{ marginTop: 8 }}>Jev sends bounded candidate snippets to TypeSafe only if the backend explicitly enables JEV_ALLOW_SOURCE_UPLOAD; otherwise search falls back to local ranking.</p>}
      {searchResults && <div style={{ marginTop: 16 }}>
        <p className="text-muted" style={{ marginBottom: 10 }}>{searchResults.total} matching symbols · {searchResults.retrieval?.profile || searchProfile}{searchResults.retrieval?.requested_profile === 'jev' ? ` (${searchResults.retrieval.jev_status})` : ''} · {searchResults.retrieval?.latency_ms?.toFixed(1)} ms</p>
        {searchResults.results.length === 0
          ? <p className="text-muted">No code matched. Index the repository or try different terms.</p>
          : searchResults.results.map((item, position) => <article className="card" key={`${item.file_path}:${item.start_line}:${position}`} style={{ padding: 14, marginBottom: 10 }}>
            <div className="page-header" style={{ marginBottom: 8 }}>
              <div>
                <strong>{item.qualified_name}</strong>
                <p className="text-muted monospace">{item.file_path}:{item.start_line}-{item.end_line}</p>
                <p className="text-muted" style={{ marginTop: 4 }}>Freshness: {item.freshness} · {Object.keys(item.ranking_signals || {}).join(' + ') || 'lexical signal'}</p>
              </div>
              <span className="badge badge-accepted">{item.relevance_score.toFixed(2)}</span>
            </div>
            <pre className="code-block" style={{ maxHeight: 300 }} tabIndex={0}>{item.source_text}</pre>
            {item.kind !== 'chunk' && <SymbolRelations repoId={repo.id} name={item.qualified_name} path={item.file_path} />}
          </article>)}
      </div>}
    </section>

    <ArchitecturePanel repo={repo} index={index} addToast={addToast} />

    <section className="card" style={{ padding: 22, marginBottom: 18 }} aria-labelledby="handoff-heading">
      <h2 id="handoff-heading" style={{ fontSize: 16, marginBottom: 12 }}>Build a handoff</h2>
      <div className="form-group">
        <label className="form-label" htmlFor="task">What is the next agent working on?</label>
        <textarea id="task" className="form-textarea" rows="3" maxLength="6000" placeholder="e.g. Add OAuth login and update the settings screen" value={task} onChange={event => setTask(event.target.value)} />
      </div>
      <div className="page-header-actions" style={{ justifyContent: 'flex-start', flexWrap: 'wrap' }}>
        <label className="form-label" htmlFor="budget" style={{ margin: 0 }}>Token budget</label>
        <input id="budget" className="form-input" type="number" min="128" max="32000" step="256" style={{ width: 130 }} value={budget} onChange={event => setBudget(event.target.value)} />
        <button className="btn btn-primary" onClick={generate} disabled={loading}>{loading ? 'Building…' : 'Generate handoff'}</button>
      </div>
    </section>

    {result && <section className="card" style={{ padding: 22 }}>
      <div className="page-header">
        <div>
          <h2 style={{ fontSize: 16 }}>Ready to paste</h2>
          <p className="page-subtitle">{result.estimated_tokens.toLocaleString()} estimated tokens · {result.included_items} of {result.available_items} records · {result.jev_used ? 'Jev relevance ranking' : 'local relevance ranking'}</p>
        </div>
        <div className="page-header-actions">
          <button className="btn btn-ghost" onClick={download}>Download .md</button>
          <button className="btn btn-primary" onClick={copy}>Copy handoff</button>
        </div>
      </div>
      <div className="handoff-grid">
        <pre className="code-block" style={{ maxHeight: 560 }} tabIndex={0} aria-label="Handoff Markdown">{result.text}</pre>
        <div><ContextGraph projectName={repo.name} records={records} caption={`Records included in this ${result.estimated_tokens.toLocaleString()}-token handoff`} /><p className="text-muted" style={{ marginTop: 8 }}>{result.omitted_items > 0 ? `${result.omitted_items} lower-ranked record(s) did not fit the budget and are not shown.` : 'Every available record fit within the budget.'}</p></div>
      </div>
      <p className="text-muted" style={{ marginTop: 10 }}>Token count is an estimate, not a model-specific tokenizer count. Saved memory summaries may be sent to Jev when configured. Code is scored locally by default; Jev code reranking and source embeddings each require separate server-side opt-in because they send bounded source snippets to external providers.</p>
    </section>}
  </>
}


const PHASE_LABEL = {
  queued: 'Waiting to start',
  fetching: 'Pulling latest commit',
  scanning: 'Listing files',
  parsing: 'Reading and parsing files',
  embedding: 'Computing embeddings',
  writing: 'Saving the index',
  graph: 'Updating the code graph',
  done: 'Finishing',
}

function JobProgress({ job }) {
  const label = PHASE_LABEL[job.phase] || job.phase
  const counts = job.files_total ? ` · ${job.files_done} / ${job.files_total} files` : ''
  return <div className="job-progress" role="status" aria-live="polite">
    <div className="job-progress-head">
      <span>{label}{counts}</span>
      {job.percent != null && <span className="monospace">{job.percent}%</span>}
    </div>
    <div className="progress-track" aria-hidden="true">
      <div className={'progress-fill' + (job.percent == null ? ' indeterminate' : '')} style={job.percent == null ? undefined : { width: job.percent + '%' }} />
    </div>
    {job.current_path && <p className="text-muted truncate monospace" style={{ marginTop: 6, fontSize: 12 }} title={job.current_path}>{job.current_path}</p>}
  </div>
}


function SymbolRelations({ repoId, name, path }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const toggle = async () => {
    const next = !open
    setOpen(next)
    if (next && !data) {
      try { setData(await api.repos.relations(repoId, { name, path })) } catch (e) { setError(e.message) }
    }
  }
  const calls = data?.outgoing.filter(r => r.relation === 'calls') || []
  const bases = data?.outgoing.filter(r => r.relation !== 'calls') || []
  return <div style={{ marginTop: 10 }}>
    <button type="button" className="btn-link" aria-expanded={open} onClick={toggle}>{open ? 'Hide relations' : 'Callers & callees'}</button>
    {open && <div className="relations-grid">
      {error ? <p className="text-muted">{error}</p> : !data ? <p className="text-muted">Loading…</p> : <>
        <RelationList title={`Called by (${data.incoming.length})`} rows={data.incoming.map(r => ({ label: r.source_name || r.source_path, cite: r.cite }))} />
        <RelationList title={`Calls (${calls.length})`} rows={calls.map(r => ({ label: r.target_name, cite: r.target_path || r.cite }))} />
        {bases.length > 0 && <RelationList title="Extends / implements" rows={bases.map(r => ({ label: r.target_name + (r.target_symbol_id ? '' : ' (external)'), cite: r.target_path || r.cite }))} />}
      </>}
    </div>}
  </div>
}

function RelationList({ title, rows }) {
  return <div>
    <h3 className="relations-title">{title}</h3>
    {rows.length === 0 ? <p className="text-muted">None found</p> : <ul className="relations-list">
      {rows.slice(0, 20).map((row, i) => <li key={i}><span>{row.label}</span> <span className="text-muted monospace">{row.cite}</span></li>)}
    </ul>}
  </div>
}

function ArchitecturePanel({ repo, index, addToast }) {
  const [summary, setSummary] = useState(null)
  const [loading, setLoading] = useState(false)
  const load = async () => {
    setLoading(true)
    try { setSummary(await api.repos.architecture(repo.id)) } catch (e) { addToast(e.message, 'error') } finally { setLoading(false) }
  }
  useEffect(() => { setSummary(null) }, [repo.id, index?.indexed_at])
  const copy = async () => {
    try { await navigator.clipboard.writeText(summary.markdown); addToast('Architecture summary copied') } catch { addToast('Clipboard permission was denied', 'error') }
  }
  return <section className="card" style={{ padding: 22, marginBottom: 18 }} aria-labelledby="architecture-heading">
    <div className="page-header" style={{ marginBottom: 12 }}>
      <div>
        <h2 id="architecture-heading" style={{ fontSize: 16 }}>Architecture</h2>
        <p className="page-subtitle">Generated from the code index: layout, entry points, core modules, call hot spots and type hierarchies, each with source citations.</p>
      </div>
      <div className="page-header-actions">
        <button className="btn btn-ghost" onClick={load} disabled={loading || !index?.file_count}>{loading ? 'Building…' : summary ? 'Rebuild' : 'Build summary'}</button>
        {summary?.indexed && <button className="btn btn-ghost" onClick={copy}>Copy Markdown</button>}
      </div>
    </div>
    {!index?.file_count && <p className="text-muted">Index the repository first.</p>}
    {summary?.indexed && <div className="architecture">
      {summary.sections.map(section => <div key={section.id} className="architecture-section">
        <h3 className="relations-title">{section.title}</h3>
        <ul className="relations-list">
          {section.items.map((item, i) => <li key={i}><span>{item.text.replace(/`/g, '')}</span>{item.cites?.length > 0 && <span className="text-muted monospace"> {item.cites.slice(0, 3).join(', ')}</span>}</li>)}
        </ul>
      </div>)}
      <p className="text-muted" style={{ marginTop: 8 }}>Static analysis of the indexed snapshot; runtime wiring and dynamic dispatch are not visible. Check important claims against the cited source.</p>
    </div>}
  </section>
}
