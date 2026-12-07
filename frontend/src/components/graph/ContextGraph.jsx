import { Component, Suspense, lazy, useEffect, useMemo, useState } from 'react'
import { KIND_STYLE, buildGraph } from '../../lib/graphLayout'

const GraphScene = lazy(() => import('./GraphScene'))

function supportsWebGL() {
  try {
    const canvas = document.createElement('canvas')
    return Boolean(window.WebGLRenderingContext && (canvas.getContext('webgl2') || canvas.getContext('webgl')))
  } catch {
    return false
  }
}

function usePrefersReducedMotion() {
  const query = '(prefers-reduced-motion: reduce)'
  const [reduced, setReduced] = useState(() => typeof window !== 'undefined' && window.matchMedia?.(query).matches)
  useEffect(() => {
    const media = window.matchMedia?.(query)
    if (!media) return
    const update = () => setReduced(media.matches)
    media.addEventListener?.('change', update)
    return () => media.removeEventListener?.('change', update)
  }, [])
  return reduced
}

class SceneBoundary extends Component {
  constructor(props) { super(props); this.state = { failed: false } }
  static getDerivedStateFromError() { return { failed: true } }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

/** Static isometric projection used without WebGL, while three.js loads, or on error. */
export function GraphFallback({ graph, label }) {
  const project = ([x, y, z]) => [x * 0.9 - z * 0.55, -y * 0.85 + (x + z) * 0.18]
  const index = new Map(graph.nodes.map(node => [node.id, node]))
  const points = graph.nodes.map(node => project(node.position))
  const xs = points.map(p => p[0]); const ys = points.map(p => p[1])
  const pad = 0.8
  const box = [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) - Math.min(...xs) + pad * 2, Math.max(...ys) - Math.min(...ys) + pad * 2]
  return <svg className="graph-canvas graph-fallback" viewBox={box.join(' ')} role="img" aria-label={label} preserveAspectRatio="xMidYMid meet">
    {graph.edges.map(([from, to]) => {
      const a = index.get(from); const b = index.get(to)
      if (!a || !b) return null
      const [x1, y1] = project(a.position); const [x2, y2] = project(b.position)
      return <line key={from + to} x1={x1} y1={y1} x2={x2} y2={y2} stroke={KIND_STYLE[b.kind]?.color} strokeOpacity={b.dim ? 0.15 : 0.4} strokeWidth="0.03" />
    })}
    {graph.nodes.map(node => {
      const [cx, cy] = project(node.position)
      return <circle key={node.id} cx={cx} cy={cy} r={node.size * 0.26} fill={KIND_STYLE[node.kind]?.color} fillOpacity={node.dim ? 0.35 : 1} />
    })}
  </svg>
}

/**
 * Connected-context visualization. `records` come from graphLayout helpers.
 * The accessible summary (legend with counts) is always rendered as text.
 */
export default function ContextGraph({ projectName, records, caption }) {
  const graph = useMemo(() => buildGraph(projectName, records), [projectName, records])
  const reducedMotion = usePrefersReducedMotion()
  const [paused, setPaused] = useState(false)
  const [webgl] = useState(supportsWebGL)
  const counts = useMemo(() => {
    const result = {}
    for (const record of records) result[record.kind] = (result[record.kind] || 0) + 1
    return result
  }, [records])
  const summary = Object.entries(counts).map(([kind, count]) => `${count} ${KIND_STYLE[kind]?.label.toLowerCase() || kind}`).join(', ')
  const label = `${caption}. ${summary || 'No saved context yet'}.`
  const fallback = <GraphFallback graph={graph} label={label} />

  return <figure className="graph">
    <div className="graph-stage">
      {webgl
        ? <SceneBoundary fallback={fallback}><Suspense fallback={fallback}><GraphScene graph={graph} paused={paused} reducedMotion={reducedMotion} label={label} /></Suspense></SceneBoundary>
        : fallback}
      {records.length === 0 && <div className="graph-empty"><strong>No saved context yet</strong><span>Add project memory, tasks, or decisions and they will appear here as connected nodes.</span></div>}
      {webgl && !reducedMotion && records.length > 0 && <button type="button" className="graph-toggle" aria-pressed={paused} onClick={() => setPaused(value => !value)}>{paused ? 'Resume motion' : 'Pause motion'}</button>}
    </div>
    <figcaption className="graph-legend">
      <span className="graph-caption">{caption}</span>
      <ul>
        {Object.entries(counts).map(([kind, count]) => <li key={kind}><span className="legend-dot" style={{ background: KIND_STYLE[kind]?.color }} aria-hidden="true" />{KIND_STYLE[kind]?.label || kind}<strong>{count}</strong></li>)}
        {records.length === 0 && <li className="text-muted">Nothing saved yet</li>}
      </ul>
    </figcaption>
  </figure>
}
