import { Button, buttonClass } from './button'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { ArrowRight, UploadCloud } from 'lucide-react'
import { useQueries } from '@tanstack/react-query'
import { activeJob, fileSize, get, hostedDemo, post, upload, useUploadLimits, useAction, useApi, url, type Dataset, type History, type Plan, type Profile, type Row, type Run } from './api'
import { runPath, useWorkspace } from './scope'
import { Alert, Badge, Chart, Details, Empty, Evidence, JsonInput, Metrics, Pager, Panel, QueryState, Table, score, sourceRow, words } from './ui'

const dimensions = (profile?: Profile | null) => Object.fromEntries(Object.entries(profile?.quality ?? {}).map(([name, dimension]) => [name, dimension.score]))
function RunTrend({ latest, runs }: { latest?: Run; runs: Run[] }) {
  const lineage: Run[] = []
  let step = latest
  while (step && step.state === 'completed' && step.profile_revision === latest?.profile_revision && lineage.length < 5) {
    lineage.unshift(step)
    const parent = step.parent_run_id
    step = parent ? runs.find(run => run.id === parent) : undefined
  }
  const history = useQueries({ queries: lineage.length > 1 ? lineage.map(run => {
    const path = runPath(run,'/validation')
    return { queryKey:[path,undefined], queryFn:({signal}: {signal:AbortSignal}) => get<History>(path,signal) }
  }) : [] })
  const points = history.map(query => query.data?.quality[0]).filter(point =>
    typeof point?.overall_before === 'number' && typeof point?.overall_after === 'number')
  if (points.length < 2) return null
  const values = (field: 'overall_before'|'overall_after') => Object.fromEntries(
    points.map((point,index) => ['Pass ' + (index + 1), Number(point?.[field])]))
  return <Panel title="Quality across completed passes"><Chart before={values('overall_before')} values={values('overall_after')} percent/></Panel>
}
export function Overview() {
  const { dataset, datasets, runs, chooseDataset, chooseRun } = useWorkspace()
  const overview = useApi<{datasets: number; pending_approvals: number; recent_runs: Run[]; completed_operations: number}>('/overview')
  const summary = useApi<{profile: Profile | null}>(dataset && '/datasets/' + dataset.id + '/summary', false, dataset?.profile_revision)
  const latest = runs.find(run => run.state === 'completed' && run.profile_revision === dataset?.profile_revision)
  const result = useApi<History>(latest && runPath(latest, '/validation'))
  const profile = dataset?.state === 'profile_ready' ? summary.data?.profile : null
  const quality = result.data?.quality[0]
  const validation = result.data?.validation[0]
  const pendingRun = runs.find(item => item.state === 'awaiting_approval' && item.profile_revision === dataset?.profile_revision)
  const pendingPlan = useApi<Plan>(pendingRun && runPath(pendingRun, '/plan'))
  const pending = pendingPlan.data?.requests.filter(request => !pendingPlan.data?.reviews.some(review => review.operation === request.operation_id && review.decision === 'approve')).length
  const navigate = useNavigate()
  return <>
    <QueryState query={summary}/><QueryState query={overview}/><QueryState query={result}/><QueryState query={pendingPlan}/>
    <Metrics items={[[ 'Active records', dataset?.metadata.rows ], ['Columns', dataset?.metadata.columns],
      ['Current quality score', score(quality ? quality.overall_after : profile?.overall_score)], ['Detected findings', profile?.findings],
      ['Resolved findings', validation?.resolved as number], ['Remaining findings', validation?.remaining as number],
      ['Corrected cells', result.data?.execution[0]?.changed_cells as number], ['Removed records', result.data?.execution[0]?.removed_rows as number],
      ['Pending approvals', pending ?? (pendingRun ? undefined : 0)]]}/>
    {!dataset && <Empty>Upload a CSV or Excel workbook to start your first analysis.</Empty>}
    {dataset && <div><Link className={buttonClass('primary')} to={pendingRun ? '/cleaning' : latest ? '/reports' : profile ? '/recommendations' : '/datasets'}
      onClick={() => { if (pendingRun || latest) chooseRun((pendingRun ?? latest)!.id) }}>Continue workflow <ArrowRight size={16}/></Link></div>}
    <div className="split"><Panel title="Data quality dimensions"><Chart values={quality?.after ?? dimensions(profile)} before={quality?.before} percent/></Panel>
      <Panel title="Issue distribution"><Chart values={profile?.categories ?? {}}/></Panel></div>
    <RunTrend latest={latest} runs={runs}/>
    <div className="split"><Panel title="Recent datasets"><Table rows={datasets.slice(0,8).map(item => ({ name: item.name, id: item.id, state: words(item.state), records: item.metadata.rows }))}
      fields={[[ 'name','Dataset'],['records','Records'],['state','Status']]} rowAction={row => { chooseDataset(String(row.id)); navigate('/datasets') }}/></Panel>
      <Panel title="Recent agent activity"><Table rows={(overview.data?.recent_runs ?? []).slice(0,8).map(item => ({ ...item, run: item.id.slice(0,8), state: words(item.state), created: new Date(item.created).toLocaleString() }))}
        fields={[[ 'run','Run'],['state','Status'],['created','Created']]} rowAction={row => { chooseDataset(String(row.dataset_id)); chooseRun(String(row.id)); navigate('/explain') }}/></Panel></div>
  </>
}
interface Preview { columns: {id:string; name:string}[]; rows: {id:string;values:(string|null)[]}[]; total: number }

export function Datasets() {
  const { dataset, chooseDataset, runs, datasets } = useWorkspace()
  const limits = useUploadLimits()
  const [file, setFile] = useState<File>()
  const [progress, setProgress] = useState(0)
  const [uploading, setUploading] = useState(false)
  const [initialSheet, setInitialSheet] = useState(0)
  const [sheet, setSheet] = useState<number>()
  const [referenceSheets, setReferenceSheets] = useState<number[]>([])
  const [referenceData, setReferenceData] = useState<Record<string,string>>({})
  const [config, setConfig] = useState('{}')
  const [page, setPage] = useState(0)
  const [row, setRow] = useState('')
  const [appliedRow, setAppliedRow] = useState('')
  const action = useAction()
  const navigate = useNavigate()
  const path = dataset && '/datasets/' + dataset.id
  const preview = useApi<Preview>(path && url(path + '/preview', { offset: page * 25, source_row: appliedRow }))
  const profile = useApi<Profile>(path && dataset?.state === 'profile_ready' ? path + '/profile?limit=1' : undefined, false, dataset?.profile_revision)
  const types = new Map(profile.data?.columns.map(column => [column.column_id, column.inferred_type]))
  return <>
    <Panel title="Upload a source file">
      <form className="stack" onSubmit={event => { event.preventDefault(); if (file && (!hostedDemo || limits.data)) void action.act(async () => {
        setProgress(0)
        setUploading(true)
        try {
          const item = await upload(file, initialSheet, setProgress, limits.data?.upload_limit_bytes)
          chooseDataset(item.id)
        } finally { setUploading(false) }
      }) }}>
        <label className="dropzone" onDragOver={event => event.preventDefault()} onDrop={event => {
          event.preventDefault(); if (!action.busy) setFile(event.dataTransfer.files[0])
        }}><UploadCloud size={28}/><strong>{file?.name || 'Choose or drop a CSV or Excel workbook'}</strong><span>CSV or XLSX{limits.data ? ' · Up to ' + fileSize(limits.data.upload_limit_bytes) : hostedDemo ? '' : ' · Up to 32 MiB'}</span>
          <input aria-label="Source file" type="file" accept=".csv,.xlsx" disabled={action.busy} onChange={event => setFile(event.target.files?.[0])}/></label>
        {limits.data && <p className="muted">Up to {limits.data.row_limit.toLocaleString()} data rows, {limits.data.column_limit} columns and {limits.data.worksheet_cell_limit.toLocaleString()} cells per worksheet. XLSX can have {limits.data.worksheet_limit} worksheets and {limits.data.workbook_cell_limit.toLocaleString()} cells total.</p>}
        {hostedDemo && !limits.data && <QueryState query={limits}/>}
        {/\.xlsx$/i.test(file?.name ?? '') && <label className="field">Initial worksheet index (zero-based)<input type="number" min={0} max={(limits.data?.worksheet_limit ?? 2048) - 1} value={initialSheet} onChange={event => setInitialSheet(event.target.valueAsNumber)}/></label>}
        {uploading && <div role="status">{progress < 1 ? 'Transferring file' : 'Validating file and reading worksheet'} <progress aria-label="Upload transfer" max={1} value={progress}/></div>}
        <div><Button type="submit" variant="primary" loading={uploading} disabled={!file || action.busy || (hostedDemo && !limits.data)}>Upload file</Button></div>
      </form>
      <Alert error={action.error}/>
    </Panel>
    {dataset && path && <>
      <Metrics items={[[ 'Source records',dataset.metadata.rows],['Columns',dataset.metadata.columns],['Source size',dataset.metadata.file_bytes.toLocaleString() + ' bytes']]}/>
      <Panel title="Dataset preview">
        <p className="muted fingerprint">SHA-256 {dataset.metadata.fingerprint}</p>
        {dataset.sheets.length > 0 && <div className="toolbar"><label className="field">Cleaning worksheet<select value={sheet ?? dataset.sheet} onChange={event => setSheet(Number(event.target.value))}>
          {dataset.sheets.map((name,index) => <option value={index} key={index}>{name}</option>)}</select></label>
          <Button disabled={action.busy || sheet === undefined || sheet === dataset.sheet} onClick={() => void action.act(async () => {
            const item = await post<Dataset>(path + '/sheet', { index: sheet })
            chooseDataset(item.id)
          })}>Open worksheet</Button></div>}
        <form className="toolbar" onSubmit={event => { event.preventDefault(); setPage(0); setAppliedRow(row) }}>
          <label className="field">Find source row<input type="number" min={2} max={(limits.data?.row_limit ?? 100000) + 1} value={row} onChange={event => setRow(event.target.value)}/></label><Button type="submit">Find row</Button></form>
        <p className="muted">Source row numbers include the header. Empty cells show as Missing. Values remain masked.</p>
        <QueryState query={preview}/><QueryState query={profile}/>
        {preview.data && <><Table fields={[[ 'row','Source row'], ...preview.data.columns.map(({id,name}) => [id, (name || id) + (types.has(id) ? ' · ' + types.get(id) : '')] as [string,string])]}
          rows={preview.data.rows.map(item => ({ row: sourceRow(item.id), ...Object.fromEntries(preview.data!.columns.map(({id}, index) => [id, item.values[index] ?? 'Missing'])) }))}/>
          <Pager page={page} total={preview.data.total} change={setPage}/></>}
      </Panel>
      <Details title="Profiling rules and reference sources">
        <JsonInput label="Profiling configuration JSON" value={config} change={setConfig}/>
        {dataset.sheets.length > 1 && <fieldset><legend>Reference worksheets</legend>{dataset.sheets.map((name, index) => index !== dataset.sheet &&
          <label className="check" key={index}><input type="checkbox" checked={referenceSheets.includes(index)} onChange={event =>
            setReferenceSheets(event.target.checked ? [...referenceSheets,index] : referenceSheets.filter(value => value !== index))}/>{name} · sheet_{index + 1}</label>)}</fieldset>}
        {datasets.some(item => item.id !== dataset.id) && <fieldset><legend>Read-only reference datasets</legend>{datasets.filter(item => item.id !== dataset.id).map(item =>
          <label className="field" key={item.id}>{item.name}<input placeholder="Reference alias (optional)" value={referenceData[item.id] ?? ''} onChange={event =>
            setReferenceData({...referenceData,[item.id]:event.target.value})}/></label>)}</fieldset>}
      </Details>
      <div><Button variant="primary" disabled={action.busy || activeJob(dataset.state)} onClick={() => void action.act(async () => {
        const refs = Object.entries(referenceData).filter(([,alias]) => alias.trim()).map(([id, alias]) => [alias.trim(), id])
        const sheetRefs = referenceSheets.map(index => ['sheet_' + (index + 1), index])
        if (new Set([...refs, ...sheetRefs].map(([alias]) => alias)).size !== refs.length + sheetRefs.length) throw new Error('Reference aliases must be unique.')
        await post(path + '/profile', { config: JSON.parse(config), references: Object.fromEntries(refs), reference_sheets: Object.fromEntries(sheetRefs) })
        navigate('/quality')
      })}>Start Data Analysis <ArrowRight size={16}/></Button></div>
      <Panel title="Dataset run history"><Table rows={runs.map(item => ({ ...item, state: words(item.state), created: new Date(item.created).toLocaleString() }))}
        fields={[[ 'created','Created'],['mode','Planning mode'],['state','Status']]}/></Panel>
    </>}
  </>
}

export function Quality() {
  const { dataset } = useWorkspace()
  const [page,setPage] = useState(0)
  const [search,setSearch] = useState('')
  const [query,setQuery] = useState('')
  const [filters,setFilters] = useState<Record<string,string>>({})
  const [column,setColumn] = useState<Row>()
  const endpoint = dataset?.state === 'profile_ready' ? `/datasets/${dataset.id}/profile` : undefined
  const baseline = useApi<Profile>(endpoint && endpoint + '?limit=1', false, dataset?.profile_revision)
  const findings = useApi<Profile>(endpoint && url(endpoint, { ...filters, search: query, offset: page * 25 }), false, dataset?.profile_revision)
  const names = useApi<Preview>(endpoint && `/datasets/${dataset?.id}/preview?limit=1`)
  const tools = useApi<{tools:{id:string}[]}>(endpoint && '/system/capabilities')
  const info = baseline.data
  const labels = new Map(names.data?.columns.map(({id,name}) => [id, name]))
  const label = (id: unknown) => labels.get(String(id)) || id || 'Dataset'
  if (!endpoint) return <Empty>{activeJob(dataset?.state) ? 'Analysis is in progress.' : <Link to="/datasets">Open Dataset Manager to start analysis.</Link>}</Empty>
  return <>
    <QueryState query={baseline}/><QueryState query={names}/><QueryState query={tools}/>
    {info && <>
      <Metrics items={[[ 'Overall quality', score(info.overall_score)],['Detected findings',info.findings],
        ['Missing cells',info.quality.completeness?.violations],['Exact duplicate members',info.exact_duplicate_rows]]}/>
      <div className="split"><Panel title="Quality dimensions"><Chart values={dimensions(info)} percent/></Panel><Panel title="Finding categories"><Chart values={info.categories}/></Panel></div>
      <div className="split"><Panel title="Missing values by column"><Chart values={Object.fromEntries(info.columns.map(item => [String(item.column_id), Number(item.missing_percent)]))} percent/></Panel>
        <Panel title="Inferred type distribution"><Chart values={info.columns.reduce<Record<string,number>>((counts,item) => {
          const type = words(item.inferred_type); counts[type] = (counts[type] ?? 0) + 1; return counts
        },{})}/></Panel></div>
      <Panel title="Column profiling"><Table rows={info.columns.map(item => ({ ...item, name: label(item.column_id) }))}
        fields={[[ 'name','Column'],['inferred_type','Inferred type'],['semantic_type','Semantic type'],['missing_count','Missing'],['distinct_count','Distinct'],['sensitive','Sensitive']]} rowAction={setColumn}/>
        {column && <Details title={String(column.name) + ' profile evidence'}><Evidence data={column}/></Details>}</Panel>
      <Panel title="Findings">
        <form className="toolbar" onSubmit={event => { event.preventDefault(); setPage(0); setQuery(search) }}><input aria-label="Search findings" placeholder="Finding ID, category or column ID" value={search} maxLength={120} onChange={event => setSearch(event.target.value)}/><Button type="submit">Search</Button></form>
        <div className="toolbar">{Object.entries({column: info.columns.map(item => String(item.column_id)), category:Object.keys(info.categories), severity:Object.keys(info.severity),
          tool: tools.data?.tools.map(tool => tool.id) ?? [], sort:['source','affected','category']}).map(([key,options]) =>
          <label className="field" key={key}>{words(key)}<select value={filters[key] ?? (key === 'sort' ? 'source' : '')} onChange={event => { setPage(0); setFilters({...filters,[key]:event.target.value}) }}>
            {key !== 'sort' && <option value="">All</option>}{options.map(value => <option key={value} value={value}>{key === 'column' ? String(label(value)) : words(value)}</option>)}</select></label>)}</div>
        <QueryState query={findings}/>
        {findings.data && <><Table rows={findings.data.issues.map(item => ({...item, category: words(item.category), column: label(item.column),
          evidence_type: words(item.category).startsWith('rule ') ? 'Configured rule violation' : /outlier|skewed|constant|rare_category|primary_key_candidate|high_cardinality/.test(String(item.category)) ? 'Statistical observation' : 'Observed condition or candidate' }))}
          fields={[[ 'id','Finding'],['category','Category'],['column','Column'],['severity','Severity'],['affected','Affected'],['evidence_type','Evidence'],['tools','Suggested tools']]}/>
          <Pager page={page} total={findings.data.filtered_findings} change={setPage}/></>}
      </Panel>
      {info.warnings.length > 0 && <Details title="Profiling warnings"><ul>{info.warnings.map((warning,index) => <li key={index}>{warning}</li>)}</ul></Details>}
      <div><Link className={buttonClass('primary')} to="/recommendations">Continue to AI Recommendations <ArrowRight size={16}/></Link></div>
    </>}
  </>
}
