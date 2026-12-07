// Deterministic layout for the context graph. No rendering dependencies, so the
// SVG fallback can use it without loading three.js.

export const KIND_STYLE = {
  project: { color: '#f4efe6', label: 'Project' },
  memory: { color: '#ffb454', label: 'Project memory' },
  task: { color: '#7cc7ff', label: 'Tasks' },
  decision: { color: '#c3a6ff', label: 'Decisions' },
  session: { color: '#7ee0b5', label: 'Agent sessions' },
  fact: { color: '#ffd88a', label: 'Memory facts' },
  code: { color: '#ff8f8f', label: 'Code evidence' },
}

// Cluster directions on a sphere (unit vectors) for each kind.
const DIRECTIONS = {
  memory: [0, 1, 0],
  task: [0.94, -0.2, 0.28],
  decision: [-0.72, -0.25, 0.65],
  session: [-0.35, -0.3, -0.89],
  fact: [0.55, 0.45, -0.7],
  code: [0.2, -0.95, 0.2],
}

function hash(value) {
  let h = 2166136261
  for (let i = 0; i < value.length; i += 1) {
    h ^= value.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return (h >>> 0) / 4294967295
}

/**
 * Build nodes/edges from context records.
 * @param {string} projectName
 * @param {{kind: string, id: string, label: string, weight?: number, dim?: boolean}[]} records
 */
export function buildGraph(projectName, records) {
  const nodes = [{ id: 'project', kind: 'project', label: projectName, position: [0, 0, 0], size: 1.25, dim: false }]
  const edges = []
  const byKind = {}
  for (const record of records) (byKind[record.kind] ||= []).push(record)
  for (const [kind, items] of Object.entries(byKind)) {
    const dir = DIRECTIONS[kind] || [hash(kind) - 0.5, hash(kind + 'y') - 0.5, hash(kind + 'z') - 0.5]
    const hubId = 'hub:' + kind
    const hub = [dir[0] * 2.4, dir[1] * 2.4, dir[2] * 2.4]
    nodes.push({ id: hubId, kind, label: KIND_STYLE[kind]?.label || kind, position: hub, size: 0.6, hub: true, dim: false })
    edges.push(['project', hubId])
    items.slice(0, 60).forEach((item, index) => {
      const a = hash(item.id) * Math.PI * 2
      const b = Math.acos(2 * hash(item.id + ':b') - 1)
      const r = 0.7 + 0.9 * Math.sqrt((index + 1) / Math.max(items.length, 1))
      const position = [
        hub[0] + r * Math.sin(b) * Math.cos(a),
        hub[1] + r * Math.sin(b) * Math.sin(a) * 0.8,
        hub[2] + r * Math.cos(b),
      ]
      const id = kind + ':' + item.id
      nodes.push({ id, kind, label: item.label, position, size: 0.22 + 0.22 * Math.min(item.weight ?? 0.5, 1), dim: Boolean(item.dim) })
      edges.push([hubId, id])
    })
  }
  return { nodes, edges }
}

/** Records for the overview graph from API data. */
export function overviewRecords({ tasks = [], decisions = [], sessions = [], facts = [], memory = null }) {
  const now = Date.now()
  const recency = stamp => {
    if (!stamp) return 0.4
    const days = (now - new Date(stamp).getTime()) / 86400000
    return Math.max(0.2, 1 - days / 60)
  }
  const records = []
  if (memory?.updated_at) {
    for (const key of ['project_goal', 'architecture_summary', 'current_task', 'custom_notes']) {
      if (memory[key]) records.push({ kind: 'memory', id: key, label: key.replace(/_/g, ' '), weight: 0.9 })
    }
  }
  tasks.forEach(t => records.push({ kind: 'task', id: t.id, label: t.title, weight: recency(t.updated_at), dim: ['completed', 'cancelled'].includes(t.status) }))
  decisions.forEach(d => records.push({ kind: 'decision', id: d.id, label: d.title, weight: recency(d.updated_at), dim: d.status !== 'accepted' }))
  sessions.forEach(s => records.push({ kind: 'session', id: s.id, label: s.objective || 'Session', weight: recency(s.updated_at) }))
  facts.forEach(f => records.push({ kind: 'fact', id: f.id, label: f.title, weight: f.confidence ?? 0.5, dim: f.conflict_status !== 'clear' || f.is_stale || Boolean(f.deleted_at) }))
  return records
}

const HANDOFF_KIND = { 'project memory': 'memory', task: 'task', decision: 'decision', session: 'session', 'memory fact': 'fact', 'code evidence': 'code', project: 'memory' }

/** Records for a generated handoff: included items are bright. */
export function handoffRecords(result) {
  return (result?.items || []).map((item, index) => ({
    kind: HANDOFF_KIND[item.kind] || 'memory',
    id: String(index) + ':' + item.title,
    label: item.title,
    weight: Math.min(1, Math.max(0.25, Number(item.relevance) || 0.5)),
  }))
}
