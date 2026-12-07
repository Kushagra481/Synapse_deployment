// Shared, accessible UI primitives: dialogs, state panels, and icons.
import { useCallback, useEffect, useId, useRef, useState } from 'react'

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/** Modal dialog with focus trap, Escape to close, and focus restore. */
export function Modal({ title, onClose, children, size = 'md', tone }) {
  const ref = useRef(null)
  const titleId = useId()
  useEffect(() => {
    const previous = document.activeElement
    const node = ref.current
    const first = node.querySelector('[data-autofocus]') || node.querySelector('.modal-body ' + FOCUSABLE) || node.querySelector(FOCUSABLE)
    first?.focus()
    const onKey = event => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose() }
      if (event.key !== 'Tab') return
      const items = [...node.querySelectorAll(FOCUSABLE)]
      if (!items.length) return
      const [head, tail] = [items[0], items[items.length - 1]]
      if (event.shiftKey && document.activeElement === head) { event.preventDefault(); tail.focus() }
      else if (!event.shiftKey && document.activeElement === tail) { event.preventDefault(); head.focus() }
    }
    node.addEventListener('keydown', onKey)
    document.body.classList.add('modal-open')
    return () => {
      node.removeEventListener('keydown', onKey)
      document.body.classList.remove('modal-open')
      previous?.focus?.()
    }
  }, [])
  return <div className="modal-overlay" onMouseDown={event => event.target === event.currentTarget && onClose()}>
    <div ref={ref} className={'modal modal-' + size + (tone ? ' modal-' + tone : '')} role={tone === 'danger' ? 'alertdialog' : 'dialog'} aria-modal="true" aria-labelledby={titleId}>
      <div className="modal-header"><h2 className="modal-title" id={titleId}>{title}</h2><button type="button" className="modal-close" aria-label="Close dialog" onClick={onClose}>×</button></div>
      {children}
    </div>
  </div>
}

/**
 * Promise-based confirmation dialog.
 * const [confirm, confirmDialog] = useConfirm(); if (await confirm({...})) ...
 */
export function useConfirm() {
  const [request, setRequest] = useState(null)
  const confirm = useCallback(options => new Promise(resolve => setRequest({ ...options, resolve })), [])
  const finish = value => { request?.resolve(value); setRequest(null) }
  const dialog = request && <Modal title={request.title} onClose={() => finish(false)} size="sm" tone={request.danger ? 'danger' : undefined}>
    <div className="modal-body"><p className="dialog-text">{request.message}</p>{request.detail && <p className="text-muted" style={{ marginTop: 10 }}>{request.detail}</p>}</div>
    <div className="modal-footer">
      <button type="button" className="btn btn-ghost" onClick={() => finish(false)} data-autofocus>{request.cancelLabel || 'Cancel'}</button>
      <button type="button" className={'btn ' + (request.danger ? 'btn-danger-solid' : 'btn-primary')} onClick={() => finish(true)}>{request.confirmLabel || 'Confirm'}</button>
    </div>
  </Modal>
  return [confirm, dialog]
}

/** Promise-based text prompt; resolves to the string, or null when cancelled. */
export function usePrompt() {
  const [request, setRequest] = useState(null)
  const [value, setValue] = useState('')
  const inputId = useId()
  const ask = useCallback(options => new Promise(resolve => { setValue(options.defaultValue || ''); setRequest({ ...options, resolve }) }), [])
  const finish = result => { request?.resolve(result); setRequest(null) }
  const dialog = request && <Modal title={request.title} onClose={() => finish(null)}>
    <form onSubmit={event => { event.preventDefault(); finish(value) }}>
      <div className="modal-body"><label className="form-label" htmlFor={inputId}>{request.label}</label><textarea id={inputId} className="form-textarea" rows={4} value={value} onChange={event => setValue(event.target.value)} placeholder={request.placeholder} data-autofocus />{request.hint && <p className="text-muted" style={{ marginTop: 8 }}>{request.hint}</p>}</div>
      <div className="modal-footer"><button type="button" className="btn btn-ghost" onClick={() => finish(null)}>Cancel</button><button type="submit" className="btn btn-primary">{request.confirmLabel || 'Save'}</button></div>
    </form>
  </Modal>
  return [ask, dialog]
}

export function Loading({ label = 'Loading…', rows = 3 }) {
  return <div className="loading-wrap" role="status" aria-live="polite">
    <div className="skeleton-stack" aria-hidden="true">{Array.from({ length: rows }, (_, i) => <div key={i} className="skeleton" style={{ width: `${92 - i * 14}%` }} />)}</div>
    <span>{label}</span>
  </div>
}

export function EmptyState({ icon, title, children, action }) {
  return <div className="empty-state">
    {icon && <div className="empty-state-icon" aria-hidden="true">{icon}</div>}
    <h3>{title}</h3>
    {children && <p>{children}</p>}
    {action && <div className="empty-state-action">{action}</div>}
  </div>
}

export function ErrorState({ title = 'Something went wrong', message, onRetry }) {
  return <div className="error-state" role="alert">
    <div className="error-state-mark" aria-hidden="true">!</div>
    <div><h3>{title}</h3>{message && <p>{message}</p>}</div>
    {onRetry && <button type="button" className="btn btn-ghost btn-sm" onClick={onRetry}>Try again</button>}
  </div>
}

const ICON_PATHS = {
  repositories: 'M4 5h6v6H4zM14 5h6v6h-6zM4 15h6v4H4zM14 15h6v4h-6z',
  overview: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 5v4l3 2',
  tasks: 'M5 6h2m4 0h8M5 12h2m4 0h8M5 18h2m4 0h8',
  memory: 'M12 4l7 4v8l-7 4-7-4V8zM12 4v16M5 8l14 8M19 8L5 16',
  decisions: 'M12 3l3 6 6 .9-4.5 4.3 1 6.3L12 17.6 6.5 20.5l1-6.3L3 9.9 9 9z',
  sessions: 'M8 4h8M9 4v4l-3 4v8h12v-8l-3-4V4',
  context: 'M4 12h10M10 6l6 6-6 6M20 4v16',
  evaluations: 'M4 20V10M10 20V4M16 20v-7M22 20H2',
  audit: 'M6 3h9l3 3v15H6zM9 9h6M9 13h6M9 17h4',
  account: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4.4 3.6-8 8-8s8 3.6 8 8',
  members: 'M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M17 11a2.5 2.5 0 1 0 0-5M21 20c0-2.6-1.6-4.8-4-5.6',
}

export function Icon({ name, size = 18 }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d={ICON_PATHS[name] || ICON_PATHS.overview} /></svg>
}

export function BrandMark() {
  return <svg className="brand-mark" width="32" height="32" viewBox="0 0 32 32" aria-hidden="true" focusable="false">
    <rect width="32" height="32" rx="8" fill="var(--accent)" />
    <g stroke="#1a1206" strokeWidth="1.6" strokeLinecap="round"><path d="M16 16 9 10M16 16l8-5M16 16v8" /></g>
    <g fill="#1a1206"><circle cx="16" cy="16" r="3.2" /><circle cx="9" cy="10" r="2" /><circle cx="24" cy="11" r="2" /><circle cx="16" cy="24" r="2" /></g>
  </svg>
}
