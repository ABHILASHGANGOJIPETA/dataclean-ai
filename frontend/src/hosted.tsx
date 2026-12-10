import { useEffect, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button } from './button'
import { get, post, sessionExpired } from './api'

export function HostedGate({ children }: { children: ReactNode }) {
  const cache = useQueryClient()
  const [active, setActive] = useState(false)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    document.documentElement.dataset.theme = localStorage.getItem('dataclean-theme') === 'dark' ? 'dark' : 'light'
    function expire() {
      setActive(false)
      cache.clear()
      sessionStorage.removeItem('dataclean-dataset')
      sessionStorage.removeItem('dataclean-run')
      setError('Your workspace expired or the service restarted. Start a new session to continue.')
    }
    window.addEventListener(sessionExpired, expire)
    get<{ active: boolean }>('/session', AbortSignal.any([controller.signal, AbortSignal.timeout(75000)]))
      .then(result => setActive(result.active))
      .catch(() => { if (!controller.signal.aborted) setError('The demo may be waking up. Wait a minute, then try again.') })
      .finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => {
      controller.abort()
      window.removeEventListener(sessionExpired, expire)
    }
  }, [cache])

  async function start() {
    setBusy(true)
    setError('')
    try {
      const result = await post<{ active: boolean }>('/session', {}, AbortSignal.timeout(75000))
      setActive(result.active)
    } catch (failure) {
      setError(failure instanceof Error && failure.name !== 'TimeoutError' && failure.name !== 'TypeError'
        ? failure.message : 'The demo may still be waking up. Wait a minute and try again.')
    } finally {
      setBusy(false)
    }
  }

  if (active) return children
  return <main className="demo-gate"><section className="card stack">
    <div className="page-head"><div><h1>DataClean AI</h1><p>Public data cleaning demo</p></div></div>
    <p>Use synthetic or public sample data only. This demo uses deterministic recommendations and sends no data to external AI or storage providers.</p>
    <p>Workspaces expire after 30 minutes or when the service restarts. Download your results before leaving. Dataset Manager shows the current CSV and XLSX upload limits.</p>
    {error && <p role="alert">{error}</p>}
    <div><Button variant="primary" disabled={busy} onClick={() => void start()}>{busy ? 'Connecting…' : 'Start a temporary session'}</Button></div>
  </section></main>
}
