// WebGL scene for the context graph. Loaded lazily so three.js stays out of the
// main bundle; ContextGraph falls back to an SVG rendering if this fails.
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { KIND_STYLE } from '../../lib/graphLayout'

export default function GraphScene({ graph, paused, reducedMotion, label }) {
  const hostRef = useRef(null)
  const stateRef = useRef({ paused, reducedMotion })
  stateRef.current.paused = paused
  stateRef.current.reducedMotion = reducedMotion

  useEffect(() => {
    const host = hostRef.current
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setClearColor(0x000000, 0)
    host.appendChild(renderer.domElement)
    renderer.domElement.setAttribute('aria-hidden', 'true')

    const scene = new THREE.Scene()
    scene.fog = new THREE.Fog(0x0c0e12, 7, 16)
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 50)
    camera.position.set(0, 1.2, 9.5)
    camera.lookAt(0, 0, 0)

    const group = new THREE.Group()
    group.rotation.x = 0.18
    scene.add(group)

    // Nodes: one instanced mesh, per-instance colour and scale.
    const geometry = new THREE.IcosahedronGeometry(1, 2)
    const material = new THREE.MeshStandardMaterial({ roughness: 0.45, metalness: 0.1 })
    const mesh = new THREE.InstancedMesh(geometry, material, graph.nodes.length)
    const matrix = new THREE.Matrix4()
    const color = new THREE.Color()
    graph.nodes.forEach((node, index) => {
      const s = node.size * 0.28
      matrix.makeScale(s, s, s).setPosition(...node.position)
      mesh.setMatrixAt(index, matrix)
      color.set(KIND_STYLE[node.kind]?.color || '#cccccc')
      if (node.dim) color.multiplyScalar(0.35)
      mesh.setColorAt(index, color)
    })
    group.add(mesh)

    // Edges.
    const index = new Map(graph.nodes.map(node => [node.id, node]))
    const points = []
    const colors = []
    for (const [from, to] of graph.edges) {
      const a = index.get(from)
      const b = index.get(to)
      if (!a || !b) continue
      points.push(...a.position, ...b.position)
      color.set(KIND_STYLE[b.kind]?.color || '#888888').multiplyScalar(b.dim ? 0.18 : 0.45)
      colors.push(color.r, color.g, color.b, color.r, color.g, color.b)
    }
    const lineGeometry = new THREE.BufferGeometry()
    lineGeometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3))
    lineGeometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
    const lineMaterial = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.8 })
    group.add(new THREE.LineSegments(lineGeometry, lineMaterial))

    scene.add(new THREE.AmbientLight(0xffffff, 0.55))
    const key = new THREE.DirectionalLight(0xfff1dc, 1.6)
    key.position.set(4, 6, 8)
    scene.add(key)

    const resize = () => {
      const { width, height } = host.getBoundingClientRect()
      if (!width || !height) return
      renderer.setSize(width, height, false)
      camera.aspect = width / height
      camera.position.z = width < 520 ? 12 : 9.5
      camera.updateProjectionMatrix()
      render()
    }
    const render = () => renderer.render(scene, camera)

    // Pointer drag rotates; keyboard arrows rotate when the host is focused.
    let dragging = null
    const onDown = event => { dragging = { x: event.clientX, y: event.clientY }; host.setPointerCapture?.(event.pointerId) }
    const onMove = event => {
      if (!dragging) return
      group.rotation.y += (event.clientX - dragging.x) * 0.008
      group.rotation.x = Math.max(-1, Math.min(1, group.rotation.x + (event.clientY - dragging.y) * 0.006))
      dragging = { x: event.clientX, y: event.clientY }
      render()
    }
    const onUp = () => { dragging = null; schedule() }
    const onKey = event => {
      const step = { ArrowLeft: [0, -0.15], ArrowRight: [0, 0.15], ArrowUp: [-0.12, 0], ArrowDown: [0.12, 0] }[event.key]
      if (!step) return
      event.preventDefault()
      group.rotation.x = Math.max(-1, Math.min(1, group.rotation.x + step[0]))
      group.rotation.y += step[1]
      render()
    }
    host.addEventListener('pointerdown', onDown)
    host.addEventListener('pointermove', onMove)
    host.addEventListener('pointerup', onUp)
    host.addEventListener('pointercancel', onUp)
    host.addEventListener('keydown', onKey)

    // Animate only while visible, the tab is shown, and motion is allowed.
    let visible = true
    let frame = 0
    let last = performance.now()
    const observer = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; schedule() })
    observer.observe(host)
    const tick = now => {
      frame = 0
      const dt = Math.min(now - last, 64)
      last = now
      group.rotation.y += dt * 0.00012
      render()
      schedule()
    }
    function schedule() {
      const { paused: p, reducedMotion: r } = stateRef.current
      if (frame || p || r || !visible || document.hidden || dragging) return
      last = performance.now()
      frame = requestAnimationFrame(tick)
    }
    const onVisibility = () => schedule()
    document.addEventListener('visibilitychange', onVisibility)
    const resizeObserver = new ResizeObserver(resize)
    resizeObserver.observe(host)
    resize()
    schedule()
    stateRef.current.schedule = () => { if (frame) { cancelAnimationFrame(frame); frame = 0 } schedule() }

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      resizeObserver.disconnect()
      document.removeEventListener('visibilitychange', onVisibility)
      host.removeEventListener('pointerdown', onDown)
      host.removeEventListener('pointermove', onMove)
      host.removeEventListener('pointerup', onUp)
      host.removeEventListener('pointercancel', onUp)
      host.removeEventListener('keydown', onKey)
      geometry.dispose(); material.dispose(); lineGeometry.dispose(); lineMaterial.dispose()
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [graph])

  useEffect(() => { stateRef.current.schedule?.() }, [paused, reducedMotion])

  return <div ref={hostRef} className="graph-canvas" tabIndex={0} role="img" aria-label={label + ' Drag or use arrow keys to rotate.'} />
}
