import { Button } from './button'
import { useMemo, useState, type ReactNode } from 'react'
import { flexRender, getCoreRowModel, useReactTable, type ColumnDef } from '@tanstack/react-table'
import { ArrowLeft, ArrowRight, ChartNoAxesColumn, RefreshCw } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Row, Job } from './api'

export const words = (value: unknown) => String(value ?? 'N/A').replaceAll('_', ' ')
export const score = (value: unknown) => typeof value === 'number' ? value.toFixed(1) + '%' : 'N/A'
export const sourceRow = (value: unknown) => String(value ?? '').match(/:r(\d+)$/)?.[1] ?? '—'
export const matches = (value: unknown, search: string) => JSON.stringify(value).toLowerCase().includes(search.trim().toLowerCase())
export function cell(value: unknown): ReactNode {
  if (value === undefined || value === null || value === '') return <span className="muted">—</span>
  if (Array.isArray(value)) return value.map(item => typeof item === 'object' ? JSON.stringify(item) : String(item)).join(', ')
  if (typeof value === 'object') return <pre>{JSON.stringify(value, null, 2)}</pre>
  return typeof value === 'boolean' ? value ? 'Yes' : 'No' : String(value)
}
export function Panel({ title, children, tools }: { title: string; children: ReactNode; tools?: ReactNode }) {
  return <section className="panel"><div className="panel-head"><h2>{title}</h2>{tools}</div>{children}</section>
}
export function Details({ title, children }: { title: string; children: ReactNode }) {
  return <details className="panel"><summary>{title}</summary><div className="detail-body">{children}</div></details>
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><ChartNoAxesColumn size={22}/><div>{children}</div></div>
}
export function Alert({ error }: { error?: string }) {
  return error ? <div role="alert" className="alert">{error}</div> : null
}
export function Loading() {
  return <div className="skeleton" role="status" aria-label="Loading workspace data"><span/><span/><span/></div>
}
export function QueryState({ query }: { query: { isLoading: boolean; isError: boolean; error: Error | null; refetch: () => unknown } }) {
  if (query.isLoading) return <Loading/>
  if (query.isError) return <div className="stack"><Alert error={query.error?.message}/><div><Button variant="warning" onClick={() => void query.refetch()}><RefreshCw size={16}/> Retry</Button></div></div>
  return null
}
export function Metrics({ items }: { items: [string, ReactNode][] }) {
  return <div className="metrics">{items.map(([name, value]) => <article key={name} className="metric"><span>{name}</span><strong>{value ?? 'N/A'}</strong></article>)}</div>
}
export function Badge({ value }: { value?: string }) {
  const status = value ?? ''
  const tone = ['failed','high','interrupted','revoked'].includes(status) ? 'danger'
    : ['medium','pending','awaiting_approval','needs_review'].includes(status) ? 'warning'
    : ['completed','approved','profile_ready','low'].includes(status) ? 'success' : ''
  return <span className={`badge ${tone}`}>{words(value)}</span>
}
export function Pager({ page, total, size = 25, change }: { page: number; total: number; size?: number; change: (p: number) => void }) {
  return <div className="pager"><span>{total ? `${page * size + 1}–${Math.min(total, (page + 1) * size)} of ${total}` : '0 results'}</span>
    <Button variant="subtle" size="icon" aria-label="Previous page" disabled={!page} onClick={() => change(page - 1)}><ArrowLeft size={16}/></Button>
    <Button variant="subtle" size="icon" aria-label="Next page" disabled={(page + 1) * size >= total} onClick={() => change(page + 1)}><ArrowRight size={16}/></Button>
  </div>
}
type Columns = [key: string, label: string][]
export function Table({ rows, fields, rowAction }: { rows: Row[]; fields?: Columns; rowAction?: (row: Row) => void }) {
  const columns = useMemo<ColumnDef<Row>[]>(() => (fields ?? Object.keys(rows[0] ?? {}).map(key => [key, words(key)] as [string,string]))
    .map(([key, label], index) => ({ id: key, header: label, accessorFn: row => row[key], cell: entry =>
      index === 0 && rowAction ? <Button variant="text" onClick={() => rowAction(entry.row.original)}>{cell(entry.getValue())}</Button> : cell(entry.getValue()) })), [fields, rows, rowAction])
  const table = useReactTable({ data: rows, columns, getCoreRowModel: getCoreRowModel() })
  if (!rows.length) return <Empty>No matching records.</Empty>
  return <div className="table-scroll" tabIndex={0} role="region" aria-label="Scrollable results"><table><thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th scope="col" key={header.id}>{flexRender(header.column.columnDef.header, header.getContext())}</th>)}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map(row => <tr key={row.id}>{row.getVisibleCells().map(entry => <td className={entry.column.id === 'after' && row.original.before !== row.original.after ? 'changed' : undefined} key={entry.id}>{flexRender(entry.column.columnDef.cell, entry.getContext())}</td>)}</tr>)}</tbody></table></div>
}
export function SearchTable({ rows, fields, label = 'Search records', rowAction }: { rows: Row[]; fields?: Columns; label?: string; rowAction?: (row: Row) => void }) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const filtered = rows.filter(row => matches(row, search))
  const current = Math.min(page, Math.max(0, Math.ceil(filtered.length / 25) - 1))
  return <div className="stack"><input aria-label={label} placeholder={label} value={search} onChange={event => { setSearch(event.target.value); setPage(0) }}/>
    <Table rows={filtered.slice(current * 25, current * 25 + 25)} fields={fields} rowAction={rowAction}/><Pager page={current} total={filtered.length} change={setPage}/></div>
}
export function Chart({ values, before, percent = false }: { values: Record<string, number | null>; before?: Record<string, number | null>; percent?: boolean }) {
  const rows = Object.entries(values).map(([name, value]) => ({ name: words(name), Current: value, Before: before?.[name] }))
  return rows.length ? <><div className="chart"><ResponsiveContainer width="100%" height="100%" minWidth={0}>
    <BarChart data={rows.slice(0, 12)} margin={{ top: 6, right: 5, left: -18, bottom: 5 }}>
      <CartesianGrid strokeDasharray="3 4" vertical={false} stroke="var(--line)"/>
      <XAxis dataKey="name" tick={{ fill: 'var(--muted)', fontSize: 11 }} interval="preserveStartEnd"/>
      <YAxis domain={percent ? [0, 100] : [0, 'auto']} tick={{ fill: 'var(--muted)', fontSize: 11 }}/>
      <Tooltip formatter={value => percent ? score(value) : String(value)} cursor={{fill:'var(--line)', opacity:.35}}
        contentStyle={{ background: 'var(--surface)', borderColor: 'var(--line)' }} itemStyle={{color:'var(--text)'}} labelStyle={{color:'var(--text)'}}/>
      {before && <><Legend formatter={value => <span className="chart-legend-label">{value}</span>}/>
        <Bar dataKey="Before" fill="var(--chart-before)" radius={[4,4,0,0]} isAnimationActive={false}/></>}
      <Bar dataKey="Current" fill="var(--chart-current)" radius={[4,4,0,0]} isAnimationActive={false}/>
    </BarChart>
  </ResponsiveContainer></div><div className="chart-key">{rows.map(row => <span key={row.name}>{row.name} <strong>{percent ? score(row.Current) : row.Current ?? 'N/A'}</strong></span>)}</div></> : <Empty>No assessed values yet.</Empty>
}
export function JobStatus({ state, job, code }: { state: string; job?: Job; code?: string }) {
  return <div className="status" role="status"><Badge value={state}/>{job?.phase && <span>{words(job.phase)}</span>}
    {job && <span>{Object.values(job.seconds).reduce((sum, value) => sum + value, 0).toFixed(1)} s recorded</span>}{code && <span>{words(code)}</span>}</div>
}
export function JsonInput({ label, value, change }: { label: string; value: string; change: (text: string) => void }) {
  return <label className="field">{label}<textarea spellCheck={false} rows={4} value={value} onChange={event => change(event.target.value)}/></label>
}
export function Evidence({ data }: { data: unknown }) { return <pre className="evidence">{JSON.stringify(data, null, 2)}</pre> }
