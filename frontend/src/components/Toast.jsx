export default function Toast({ toasts = [] }) {
  const polite = toasts.filter(toast => toast.type !== 'error')
  const urgent = toasts.filter(toast => toast.type === 'error')
  const render = toast => <div className={'toast ' + (toast.type || 'success')} key={toast.id}><span className="toast-mark" aria-hidden="true">{toast.type === 'error' ? '!' : '✓'}</span><span>{toast.msg}</span></div>
  // The live regions stay mounted so screen readers announce new messages.
  return <div className="toast-container">
    <div role="status" aria-live="polite">{polite.map(render)}</div>
    <div role="alert" aria-live="assertive">{urgent.map(render)}</div>
  </div>
}
