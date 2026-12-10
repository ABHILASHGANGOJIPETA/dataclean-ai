import { Button, buttonClass, type ButtonVariant } from './button'
import { useEffect, useState } from 'react'
import { Download, Eye, FileText } from 'lucide-react'
import { download, post, reportBlob, useAction, useApi, url, type History, type Plan, type Profile, type Row, type Run } from './api'
import { runPath, useWorkspace } from './scope'
import { Alert, Badge, Chart, Details, Empty, Evidence, JsonInput, Metrics, Pager, Panel, QueryState, SearchTable, Table, score, sourceRow, words } from './ui'

export function Explain() {
  const {run} = useWorkspace()
  return run?.ledger_id ? <RunExplanation key={run.id} run={run}/> : <Empty>Select a run with recorded governance history.</Empty>
}
function RunExplanation({run}: {run:Run}) {
  const history = useApi<History>(runPath(run, '/history'))
  const plan = useApi<Plan>(run.revision ? runPath(run,'/plan') : undefined)
  const [operation,setOperation] = useState('')
  const [filters,setFilters] = useState<Record<string,string>>({})
  const [page,setPage] = useState(0)
  const [detail,setDetail] = useState<Row>()
  const action = useAction()
  const audit = useApi<{total:number;items:Row[]}>(url('/runs/' + run.id + '/audit', {
    dataset_id:run.dataset_id, ...filters, offset:page * 25,
  }))
  const view = history.data
  const changes = (view?.masked_changes ?? []).filter(item => !operation || item.operation_id === operation)
  const filtered = changes.map(item => ({...item, row:sourceRow(item.row_id),
    column:plan.data?.column_names[String(item.column_id)] || item.column_id }))
  return <>
    <QueryState query={history}/><QueryState query={audit}/><QueryState query={plan}/><Alert error={action.error}/>
    {view && <>
      <Panel title="Audit integrity" tools={<Badge value={view.integrity_verified ? 'approved' : 'failed'}/>}>
        <p>{view.integrity_verified ? 'The backend verified the workspace audit event chain.' : 'The workspace audit event chain failed verification.'}</p>
        {['completed','rolled_back'].includes(run.state) && <Button variant="download" disabled={action.busy} onClick={() => void action.act(
          () => download(runPath(run,'/downloads/decisions'),'decisions'), false)}><Download size={16}/> Download explanation</Button>}
      </Panel>
      <Panel title="Operation explanations"><SearchTable rows={view.operations} fields={[[ 'operation_id','Operation'],['tool','Tool'],['strategy','Strategy'],
        ['rationale','Recorded rationale'],['provider','Provider'],['approval_decision','Approval'],['execution','Outcome']]} rowAction={setDetail}/>
        {detail && <Details title={'Explanation for ' + detail.operation_id}><Evidence data={detail}/></Details>}</Panel>
      <Panel title="Masked change history"><label className="field">Operation filter<select value={operation} onChange={event => setOperation(event.target.value)}>
        <option value="">All operations</option>{[...new Set(view.masked_changes.map(item => String(item.operation_id)))].map(id => <option key={id}>{id}</option>)}</select></label>
        <SearchTable rows={filtered} fields={[[ 'row','Source row'],['column','Column'],['operation_id','Operation'],['before','Before'],['after','After'],
          ['validation_passed','Validated']]} label="Search masked changes"/></Panel>
    </>}
    <Panel title="Audit timeline">
      <form className="toolbar" onSubmit={event => {
        event.preventDefault(); setPage(0)
        setFilters(Object.fromEntries([...new FormData(event.currentTarget)].map(([key,value]) => [key,String(value)])))
      }}>
        <label className="field">Operation ID<input name="operation"/></label><label className="field">Event type<input name="event"/></label>
        <label className="field">From<input type="date" name="date_from"/></label><label className="field">To<input type="date" name="date_to"/></label>
        <Button type="submit">Filter events</Button>
      </form>
      {audit.data && <><Table rows={audit.data.items.map(item => ({...item, at:new Date(String(item.at)).toLocaleString()}))}
        fields={[[ 'at','Time'],['event','Event'],['operation_id','Operation']]}/>
        <Pager page={page} total={audit.data.total} change={setPage}/></>}
    </Panel>
  </>
}
interface Rule extends Row { rule_id:string; version:number; state:string; spec:Row }
const transitions:Record<string,string[]> = {draft:['approved','revoked'],approved:['deactivated','revoked'],deactivated:['revoked']}
export function Memory() {
  const {dataset} = useWorkspace()
  const rules = useApi<Rule[]>('/rules')
  const path = dataset?.state === 'profile_ready' ? '/datasets/' + dataset.id : undefined
  const compatible = useApi<{matches:Row[];excluded:Row}>(path && path + '/rules')
  const findings = useApi<Profile>(path && path + '/profile?tool=map_categories&limit=100')
  const storage = useApi<Row>('/system/storage')
  const [selected,setSelected] = useState('')
  const [state,setState] = useState('')
  const [filter,setFilter] = useState('')
  const [confirmed,setConfirmed] = useState(false)
  const [spec,setSpec] = useState('{}')
  const action = useAction()
  const items = rules.data ?? []
  const ref = (item:Rule) => item.rule_id + '/versions/' + item.version
  const current = items.find(item => ref(item) === selected)
  const valid = findings.data?.issues.filter(item => item.column) ?? []
  return <>
    <QueryState query={rules}/><QueryState query={compatible}/><QueryState query={findings}/><QueryState query={storage}/><Alert error={action.error}/>
    <Metrics items={['approved','draft','revoked'].map(status => [words(status),items.filter(item => item.state === status).length])}/>
    <Panel title="Reusable rule library"><label className="field">Rule status<select value={filter} onChange={event => setFilter(event.target.value)}>
      <option value="">All statuses</option>{['approved','draft','revoked','deactivated'].map(status => <option key={status}>{status}</option>)}</select></label>
      <SearchTable rows={items.filter(item => !filter || item.state === filter).map(item => ({...item, ref:ref(item), tool:item.spec.tool,
        category:item.spec.issue_category, schema:item.spec.schema_signature}))} fields={[[ 'rule_id','Rule'],['version','Version'],['state','Status'],['tool','Tool'],
        ['category','Category'],['created_at','Created'],['last_used_at','Last used']]} rowAction={item => {
          setSelected(String(item.ref)); setConfirmed(false); setState(''); setSpec(JSON.stringify(item.spec,null,2))
        }}/></Panel>
    {current && <Panel title={'Manage rule version ' + current.version}>
      <Evidence data={current}/>
      {transitions[current.state]?.length > 0 && <div className="toolbar"><label className="field">Rule decision<select aria-label="Rule decision" value={state} onChange={event => {
        setState(event.target.value); setConfirmed(false)
      }}><option value="">Choose a decision</option>{transitions[current.state].map(value => <option key={value}>{value}</option>)}</select></label>
        <label className="check"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)}/> Confirm separate reusable-rule decision</label>
        <Button variant={state === 'approved' ? 'success' : state === 'revoked' ? 'destructive' : state === 'deactivated' ? 'warning' : 'secondary'} disabled={!state || !confirmed || action.busy} onClick={() => void action.act(async () => {
          await post('/rules/' + selected + '/state',{status:state}); setConfirmed(false); setState('')
        })}>Apply rule decision</Button></div>}
    </Panel>}
    {compatible.data && <Panel title="Matches for the active dataset"><Table rows={compatible.data.matches}/>
      <Details title="Compatibility exclusions"><Evidence data={compatible.data.excluded}/></Details></Panel>}
    {path && valid.length > 0 && <Details title="Draft a scoped category mapping">
      <form className="toolbar" onSubmit={event => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const finding = valid.find(item => item.id === data.get('issue'))
        if (finding) void action.act(() => post(path + '/rules', {issue:finding.id,column:finding.column,
          mapping:{[String(data.get('old')).trim()]:String(data.get('new')).trim()}}))
      }}><label className="field">Finding<select name="issue">{valid.map(item => <option key={String(item.id)} value={String(item.id)}>{String(item.id)} · {words(item.category)}</option>)}</select></label>
        <label className="field">Existing category code<input name="old" required/></label><label className="field">Approved category code<input name="new" required/></label>
        <Button type="submit" disabled={action.busy}>Save category rule draft</Button></form>
    </Details>}
    <Details title={current ? 'Draft a new rule version' : 'Create rule draft'}><JsonInput label="Complete rule specification JSON" value={spec} change={setSpec}/>
      <div className="toolbar"><Button disabled={action.busy} onClick={() => void action.act(() =>
        post(current ? '/rules/' + current.rule_id + '/versions' : '/rules', {specification:JSON.parse(spec)}))}>Save rule draft</Button>
        {current && <Button onClick={() => { setSelected(''); setSpec('{}') }}>Create separate rule</Button>}</div></Details>
    {storage.data && <Panel title="Storage"><p>SQLite · {words(storage.data.sqlite)}</p><p>Astra summary sync · {storage.data.cloud_opt_in_enabled ? 'Opt-in available' : 'Disabled'}</p></Panel>}
  </>
}

interface Exports { source_format:string; default_excel:string; layout_available:boolean; layout_reason:string|null; notes:string[] }
type ReportOptions = {reports:Record<string,{available:boolean;reason:string|null}>}
const reportNames = {
  profile:'Data quality report',quality:'Cleaning comparison report',plan:'AI recommendation report',
  decisions:'Explainable AI report',audit:'Masked audit report',summary:'Run summary',
}
export function Reports() {
  const {run,dataset} = useWorkspace()
  const action = useAction()
  if (run) return <RunReports run={run} key={run.id}/>
  if (!dataset) return <Empty>Select a dataset to open its reports.</Empty>
  return <Panel title="Data quality report">
    <p className="muted">Run reports become available as planning and cleaning record the required evidence.</p>
    <Alert error={action.error}/>
    {dataset.state !== 'profile_ready' && <p>Start data analysis to make the quality report available.</p>}
    <Button variant="download" loading={action.busy} disabled={dataset.state !== 'profile_ready'} onClick={() => void action.act(
      () => download('/datasets/' + dataset.id + '/downloads/profile-pdf','profile-pdf'),false
    )}><Download size={16}/> Download Data Quality Report</Button>
    {action.busy && <p role="status">Preparing data quality report…</p>}
  </Panel>
}
function RunReports({run}: {run:Run}) {
  const complete = run.state === 'completed'
  const history = useApi<History & {sync:Row[]}>(run.ledger_id ? runPath(run,'/history') : undefined)
  const exports = useApi<Exports>(complete ? runPath(run,'/export-options') : undefined)
  const storage = useApi<Row>('/system/storage')
  const reports = useApi<ReportOptions>(runPath(run,'/report-options'),false,run.state)
  const [confirm,setConfirm] = useState(false)
  const [sync,setSync] = useState<unknown>()
  const action = useAction()
  const [generating,setGenerating] = useState('')
  const [previewKind,setPreviewKind] = useState('')
  const [preview,setPreview] = useState('')
  const [previewError,setPreviewError] = useState('')
  useEffect(() => {
    if (!previewKind) return
    const abort = new AbortController()
    let object = ''
    reportBlob(runPath(run,'/downloads/' + previewKind),abort.signal).then(blob => {
      if (abort.signal.aborted) return
      object = URL.createObjectURL(blob)
      setPreview(object)
    }).catch((error:unknown) => {
      if (!abort.signal.aborted) setPreviewError(error instanceof Error ? error.message : 'PDF preview failed.')
    })
    return () => { abort.abort(); if (object) URL.revokeObjectURL(object) }
  },[run.id,run.dataset_id,previewKind])
  const quality = history.data?.quality[0]
  const validation = history.data?.validation[0]
  const execution = history.data?.execution[0]
  const resolved = Number(validation?.resolved)
  const denominator = resolved + Number(validation?.remaining)
  function file(kind:string, label:string, enabled:boolean, variant:ButtonVariant = 'slate') {
    return <Button key={kind} variant={variant} loading={generating === label} disabled={!enabled || action.busy}
      onClick={() => void action.act(async () => {
        setGenerating(label)
        try { await download(runPath(run,'/downloads/' + kind),kind) } finally { setGenerating('') }
      },false)}><Download size={16}/> {label}</Button>
  }
  function changePreview(kind: string) {
    setPreview('')
    setPreviewError('')
    setPreviewKind(kind === previewKind ? '' : kind)
  }
  const availability = (kind:string) => reports.data?.reports[kind]
  const ready = (kind:string) => Boolean(availability(kind)?.available) && !(previewKind && !preview && !previewError)
  function reportCard(kind:string, label:string, primary = false) {
    return <article className={primary ? 'report-card report-card--complete' : 'report-card'} key={kind}>
      <h3><FileText size={17}/> {label}</h3>
      <div className="toolbar">
        {file(kind,primary ? 'Download Complete Report' : label,ready(kind),primary ? 'primary' : 'download')}
        <Button variant="preview" disabled={!availability(kind)?.available || action.busy} onClick={() => changePreview(kind)}
          aria-expanded={previewKind === kind} aria-label={'Preview ' + label}><Eye size={16}/> Preview PDF</Button>
      </div>
      {availability(kind)?.reason && <p className="muted">{availability(kind)?.reason}</p>}
    </article>
  }
  return <>
    <QueryState query={history}/><QueryState query={exports}/><QueryState query={storage}/><Alert error={action.error}/>
    {generating && <div role="status" className="panel">Preparing {generating.toLowerCase()}…</div>}
    <Metrics items={[[ 'Quality before',score(quality?.overall_before)],['Quality after',score(quality?.overall_after)],
      ['Finding resolution',score(denominator > 0 ? resolved / denominator * 100 : undefined)],['Corrected cells',execution?.changed_cells as number],
      ['Removed records',execution?.removed_rows as number],['Remaining findings',validation?.remaining as number],['Validation',validation ? words(validation.status) : 'N/A'],
      ['Execution duration',typeof execution?.seconds === 'number' ? execution.seconds.toFixed(3) + ' s' : 'N/A']]}/>
    <p className="muted">Quality scores reflect the backend’s assessed checks. Correction accuracy requires separate labeled reference evidence.</p>
    {quality && <Panel title="Before and after quality dimensions"><Chart values={quality.after} before={quality.before} percent/>
      {Boolean(quality.quality_excludes_new_features) && <p>Comparable quality excludes new derived columns. Full output score {score(quality.overall_after_all_columns)}.</p>}</Panel>}
    {history.data && <Panel title="Cleaning results"><Table rows={history.data.operations} fields={[[ 'operation_id','Operation'],['tool','Tool'],['execution','Outcome'],['validation','Validation']]}/></Panel>}
    <Panel title="Cleaned data downloads">
      {exports.data?.source_format === 'xlsx' && <><div className="toolbar">
        {file('xlsx-layout','Cleaned Excel — Preserve Original Layout',exports.data.layout_available,'primary')}</div>
        {exports.data.layout_reason && <Alert error={exports.data.layout_reason}/>}
        {exports.data.notes.map(note => <p key={note}>{note}</p>)}</>}
      <div className="toolbar">{file('xlsx-table','Cleaned Excel — Standard Table Format',complete,'download')}
        {file('csv','Cleaned CSV',complete)}</div>
      {!complete && <p className="muted">Cleaned datasets become available after successful execution and validation.</p>}
    </Panel>
    <Panel title="Business reports · PDF">
      <QueryState query={reports}/>
      {reportCard('complete-pdf','Complete Consolidated Data Intelligence Report',true)}
      <div className="report-grid">{Object.entries(reportNames).map(([kind,label]) => reportCard(kind + '-pdf',label))}</div>
      {previewKind && <section className="stack" aria-label="PDF report preview">
        <div className="toolbar"><Button variant="subtle" onClick={() => changePreview(previewKind)}>Close preview</Button>
          {preview && <a className={buttonClass('preview')} href={preview} target="_blank" rel="noopener noreferrer">Open PDF in a new tab</a>}</div>
        <Alert error={previewError}/>
        {!preview && !previewError && <p role="status">Generating PDF preview…</p>}
        {preview && <iframe className="report-preview" title="PDF report preview" src={preview}/>}
      </section>}
    </Panel>
    <Panel title="Masked change history · Excel">
      {availability('changes-xlsx')?.reason && <p className="muted">{availability('changes-xlsx')?.reason}</p>}
      <div>{file('changes-xlsx','Download Masked Change History',ready('changes-xlsx'),'download')}</div>
    </Panel>
    <Details title="Technical exports · JSON">
      <div className="toolbar">{Object.entries({...reportNames,changes:'Masked change history',findings:'Remaining findings'})
        .map(([kind,label]) => file(kind,label + ' JSON',complete || run.state === 'rolled_back' ||
          kind === 'plan' && Boolean(run.revision)))}
        {file('audit-full','Complete masked audit JSON',ready('audit-full'))}</div>
    </Details>
    {storage.data && <Panel title="Summary synchronization">
      <p>Astra DB · {storage.data.cloud_opt_in_enabled ? 'Opt-in available' : 'Disabled'}</p>
      {history.data?.sync?.length ? <Table rows={history.data.sync}/> : <p>No synchronization is recorded for this run.</p>}
      {Boolean(storage.data.cloud_opt_in_enabled) && complete && <><label className="check"><input type="checkbox" checked={confirm} onChange={event => setConfirm(event.target.checked)}/>
        Authorize synchronization of the sanitized summary for this run</label>
        <Button disabled={!confirm || action.busy} onClick={() => void action.act(async () => {
          setConfirm(false); setSync(await post(runPath(run,'/sync'), {revision:run.revision,confirm:true}))
        })}>Synchronize summary</Button></>}{sync != null && <Evidence data={sync}/>}
    </Panel>}
  </>
}
