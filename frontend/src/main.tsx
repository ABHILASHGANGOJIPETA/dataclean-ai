import { Button, buttonClass } from './button'
import { useEffect, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, NavLink, Route, Routes, useLocation } from 'react-router'
import { QueryClient, QueryClientProvider, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, BarChart3, Bot, ChevronRight, Database, Download, Layers, Menu, Moon, Settings2, ShieldCheck, Sparkles, Sun, Workflow } from 'lucide-react'
import { type Dataset, type Run, type Row, url, useApi, activeJob, hostedDemo } from './api'
import { HostedGate } from './hosted'
import { Details, Evidence, JobStatus, QueryState, words } from './ui'
import { Overview, Datasets, Quality } from './data-pages'
import { Recommendations, Cleaning } from './workflow'
import { Explain, Memory, Reports } from './governance'
import { Workspace, type Scope } from './scope'
import './style.css'

const pages = [
  ['/', 'Overview', Layers, 'Monitor data quality and recent cleaning activity across your workspace.', Overview],
  ['/datasets', 'Dataset Manager', Database, 'Import data, select worksheets and configure profiling.', Datasets],
  ['/quality', 'Data Quality Analysis', BarChart3, 'Investigate quality dimensions, column evidence and detected findings.', Quality],
  ['/recommendations', 'AI Recommendations', Sparkles, 'Generate a reviewable cleaning plan from recorded profiling evidence.', Recommendations],
  ['/cleaning', 'Cleaning Workspace', Workflow, 'Review proposed changes, record approvals and validate the working copy.', Cleaning],
  ['/explain', 'Explainable AI', ShieldCheck, 'Trace operations, approvals and outcomes through recorded evidence.', Explain],
  ['/memory', 'Agent Memory', Bot, 'Manage reusable rules and inspect compatibility with the selected dataset.', Memory],
  ['/reports', 'Reports and Downloads', Download, 'Compare quality outcomes and download validated artifacts.', Reports],
] as const

function Shell() {
  const location = useLocation()
  const cache = useQueryClient()
  const [collapsed, setCollapsed] = useState(false)
  const [settings, setSettings] = useState(false)
  const [dark, setDark] = useState(localStorage.getItem('dataclean-theme') === 'dark')
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  const [datasetId, setDataset] = useState(() => sessionStorage.getItem('dataclean-dataset') || '')
  const [runId, setRun] = useState(() => sessionStorage.getItem('dataclean-run') || '')
  const [search, setSearch] = useState('')
  const datasets = useApi<Dataset[]>('/datasets')
  const health = useApi<{status:string;version:string}>('/health')
  const providers = useApi<Row>(settings ? '/system/providers' : undefined)
  const storage = useApi<Row>(settings ? '/system/storage' : undefined)
  const items = datasets.data ?? []
  const base = items.find(item => item.id === datasetId) ?? items[0]
  const selected = useApi<Dataset>(base && '/datasets/' + base.id, true)
  const dataset = selected.data ?? base
  const runs = useApi<Run[]>(dataset && url('/runs', { dataset_id: dataset.id, history: true }))
  const archive = ['/explain','/reports'].includes(location.pathname)
  const candidates = (runs.data ?? []).filter(run => archive || run.profile_revision === dataset?.profile_revision)
  const live = candidates.find(run => run.id === runId) ?? candidates.find(run => run.mode !== 'mock' || activeJob(run.state)) ?? candidates[0]
  const runInfo = useApi<Run>(live && url('/runs/' + live.id, { dataset_id: dataset?.id }), true)
  const run = runInfo.data ?? live
  useEffect(() => {
    const refreshed = runInfo.data
    if (!refreshed || refreshed.state === live?.state) return
    const path = url('/runs', {dataset_id:refreshed.dataset_id, history:true})
    cache.setQueryData<Run[]>([path,undefined], items => items?.map(item => item.id === refreshed.id ? refreshed : item))
    void cache.invalidateQueries({queryKey:['/overview']})
  },[cache,runInfo.data,live?.state])
  useEffect(() => {
    const refreshed = selected.data
    if (!refreshed || (refreshed.state === base?.state && refreshed.profile_revision === base?.profile_revision)) return
    cache.setQueryData<Dataset[]>(['/datasets',undefined], items => items?.map(item => item.id === refreshed.id ? refreshed : item))
  },[cache,selected.data,base?.state,base?.profile_revision])
  function chooseRun(id: string) { setRun(id); sessionStorage.setItem('dataclean-run', id) }
  function chooseDataset(id: string) { setDataset(id); sessionStorage.setItem('dataclean-dataset', id); chooseRun('') }
  const scope: Scope = { dataset, run, datasets: items, chooseDataset, chooseRun, runs: runs.data ?? [] }
  const current = pages.find(page => page[0] === location.pathname) ?? pages[0]
  const showRun = ['/recommendations','/cleaning','/explain','/reports'].includes(current[0])
  return <Workspace.Provider value={scope}><div className={'app ' + (collapsed ? 'collapsed' : '')}>
    <a className="skip" href="#main" onClick={event => { event.preventDefault(); document.getElementById('main')?.focus() }}>Skip to content</a>
    <aside className="sidebar"><Link className="brand" to="/" aria-label="DataClean AI home"><span className="logo"><Layers size={23}/></span><span className="brand-text">DataClean <b>AI</b><small>DATA INTELLIGENCE</small></span></Link>
      <nav aria-label="Workspace">{pages.map(([path, title, Icon]) => <NavLink end to={path} key={path} title={title} aria-label={title}><Icon size={19}/><span>{title}</span></NavLink>)}</nav>
      <Button variant="subtle" className="settings" onClick={() => setSettings(!settings)} aria-expanded={settings} aria-label="System settings"><Settings2 size={19}/><span>System settings</span></Button>
    </aside>
    <div className="body"><header className="topbar"><div className="crumb"><Button variant="subtle" size="icon" aria-label="Toggle sidebar" aria-pressed={collapsed} onClick={() => setCollapsed(!collapsed)}><Menu size={20}/></Button><span>Workspace</span><ChevronRight size={15}/><strong>{current[1]}</strong></div>
      <div className="top-actions"><Button variant="subtle" className="connection" onClick={() => void health.refetch()} aria-label="Refresh backend status"><i className={health.isError || datasets.isError ? 'offline' : health.data ? 'online' : ''}/>{health.isError || datasets.isError ? 'Disconnected' : health.data ? (hostedDemo ? 'Public demo' : 'Local backend') : 'Connecting'}</Button>
      <Button variant="subtle" size="icon" aria-label={dark ? 'Use light theme' : 'Use dark theme'} onClick={() => { localStorage.setItem('dataclean-theme', dark ? 'light' : 'dark'); setDark(!dark) }}>{dark ? <Sun size={19}/> : <Moon size={19}/>}</Button></div></header>
    <main id="main" tabIndex={-1}><div className="page-head"><div><h1>{current[1]}</h1><p>{current[3]}</p></div>{current[0] === '/' && <Link to="/datasets" className={buttonClass('primary')}>Upload dataset <ArrowUpRight size={17}/></Link>}</div>
    {settings && <Details title="System settings and AI engine"><QueryState query={providers}/><QueryState query={storage}/>{providers.data && <Evidence data={providers.data}/>}
      {storage.data && <Evidence data={storage.data}/>}</Details>}
    <div className="context"><label className="field">Dataset search<input type="search" placeholder="Find datasets" value={search} onChange={event => setSearch(event.target.value)}/></label>
      <label className="field">Active dataset<select aria-label="Active dataset" value={dataset?.id ?? ''} onChange={event => chooseDataset(event.target.value)}>
        {!dataset && <option value="">No dataset selected</option>}
        {items.filter(item => item.id === dataset?.id || item.name.toLowerCase().includes(search.toLowerCase())).map(item => <option key={item.id} value={item.id}>{item.name}{item.sheets.length ? ' · ' + item.sheets[item.sheet] : ''}</option>)}</select></label>
      {showRun && <label className="field">Cleaning run<select aria-label="Cleaning run" value={run?.id ?? ''} onChange={event => chooseRun(event.target.value)}>
        {!run && <option value="">No run selected</option>}{candidates.map(item => <option key={item.id} value={item.id}>{item.id.slice(0,8)} · {words(item.state)} · {words(item.mode)}</option>)}</select></label>}
      {dataset && <JobStatus state={showRun && run ? run.state : dataset.state} job={showRun && run ? run.job : dataset.job} code={showRun && run ? run.code : dataset.code}/>}</div>
    <QueryState query={datasets}/><QueryState query={selected}/>{showRun && <><QueryState query={runs}/><QueryState query={runInfo}/></>}
    {datasets.data !== undefined && <Routes>{pages.map(([path, , , , Page]) => <Route key={path} path={path} element={<PageScope id={dataset?.id ?? ''}><Page/></PageScope>}/>)}
      <Route path="*" element={<Link to="/">Return to Overview</Link>}/></Routes>}</main>
    <footer>DataClean AI <span>Intelligent Data Quality &amp; Automation Platform</span></footer></div>
  </div></Workspace.Provider>
}
function PageScope({ id, children }: { id: string; children: ReactNode }) { return <div className="stack" key={id}>{children}</div> }
const query = new QueryClient({ defaultOptions: { queries: { staleTime: 3000, retry: false, refetchOnWindowFocus: true } } })
createRoot(document.getElementById('root')!).render(<QueryClientProvider client={query}><HashRouter>{hostedDemo ? <HostedGate><Shell/></HostedGate> : <Shell/>}</HashRouter></QueryClientProvider>)
