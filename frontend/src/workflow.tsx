import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { Check, Play, RotateCcw, Sparkles, X } from 'lucide-react'
import { Button, buttonClass } from './button'
import { activeJob, hostedDemo, post, useAction, useApi, type History, type Plan, type Row, type Run } from './api'
import { runPath, useWorkspace } from './scope'
import { Alert, Badge, Details, Empty, Evidence, JsonInput, Metrics, Panel, QueryState, SearchTable, Table, sourceRow, words } from './ui'

const labels: Record<string,string> = {
  live_ai: 'Live AI', local_fallback: 'Deterministic local fallback', deterministic: 'Deterministic local rules',
  scripted: 'Scripted test provider', unavailable: 'Planning unavailable',
}
const reviewable = (run?: Run) => Boolean(run?.revision && ['awaiting_approval','preview_ready'].includes(run.state))
const coverageFields: [string,string][] = [['id','Finding'],['type','Category'],['column','Column'],['state','Disposition'],
  ['evidence_type','Evidence'],['reason','Recorded reason'],['tools','Alternatives'],['approval','Approval']]

function Coverage({ data, select }: { data: Record<string,Row>; select?: (finding: Row) => void }) {
  const [choice, setChoice] = useState<Row>()
  return <><SearchTable rows={Object.values(data)} fields={coverageFields} label="Search finding coverage" rowAction={finding => {
    setChoice(finding)
    select?.(finding)
  }}/>
    {choice && <Details title={'Strategy evidence for ' + choice.id}><Evidence data={choice}/></Details>}</>
}
function Activity({ run }: { run?: Run }) {
  const events = Object.entries(run?.job?.seconds ?? {}).map(([phase, elapsed]) => ({phase:words(phase), elapsed:elapsed.toFixed(3) + ' s'}))
  return <Panel title="Agent activity">{run?.job?.phase && <p className="toolbar"><Badge value={run.state}/> {words(run.job.phase)}</p>}
    <Table rows={events} fields={[[ 'phase','Recorded phase'],['elapsed','Duration']]}/></Panel>
}
interface Providers { live_enabled: boolean; models: Row[] }
export function Recommendations() {
  const { dataset, run, chooseRun } = useWorkspace()
  const [params] = useSearchParams()
  const parent = params.get('from') === run?.id && run?.state === 'completed' ? run : undefined
  const [confirm, setConfirm] = useState(false)
  const [mode, setMode] = useState<'auto'|'manual'|'mock'>('auto')
  const [recipes, setRecipes] = useState('[]')
  const [budget, setBudget] = useState(500)
  const [iterations, setIterations] = useState(5)
  const [showStrategies,setShowStrategies] = useState(false)
  const [tool,setTool] = useState('')
  const [recipeFinding,setRecipeFinding] = useState<Row>()
  const providers = useApi<Providers>('/system/providers')
  const path = dataset && '/datasets/' + dataset.id
  const plan = useApi<Plan>(run?.revision && !activeJob(run.state) ? runPath(run,'/plan') : undefined)
  const strategies = useApi<Record<string,Row>>(showStrategies && dataset?.state === 'profile_ready' ?
    parent ? runPath(parent,'/findings') : path + '/strategies' : undefined)
  const capabilities = useApi<{tools:(Row & {id:string})[]}>(showStrategies ? '/system/capabilities' : undefined)
  const memory = useApi<{matches: Row[]}>(dataset?.state === 'profile_ready' ? path + '/rules' : undefined)
  const action = useAction()
  const navigate = useNavigate()
  const view = plan.data
  if (!dataset || !path) return <Empty>Select and analyze a dataset first.</Empty>
  const canPlan = dataset.state === 'profile_ready' && !activeJob(run?.state) && !reviewable(run)
  return <>
    <Panel title={parent ? 'Plan from the latest cleaned revision' : 'Generate recommendations'}>
      <p>Review proposed strategies and approve higher-risk changes before execution.</p>
      {dataset.state !== 'profile_ready' && <Link to="/datasets">Start data analysis</Link>}
      {reviewable(run) && <p><Link to="/cleaning">Review or reject the current plan before generating another.</Link></p>}
      <QueryState query={providers}/>
      {mode === 'auto' && providers.data?.live_enabled && <label className="check"><input type="checkbox" checked={confirm} onChange={event => setConfirm(event.target.checked)}/>
        Allow sending sanitized profiling context to external AI providers for this request</label>}
      {(!providers.data?.live_enabled || !confirm || mode !== 'auto') && <p className="muted">{hostedDemo ? 'This demo uses deterministic local rules.' : 'Planning will run locally.'}</p>}
      <Details title="AI Engine Details">
        <label className="field">Planning mode<select value={mode} onChange={event => {
          setMode(event.target.value as typeof mode); setConfirm(false)
        }}><option value="auto">Automatic with explicit live consent</option><option value="manual">Deterministic local</option>
          {!hostedDemo && !parent && <option value="mock">Scripted test provider</option>}</select></label>
        {providers.data && <Evidence data={providers.data}/>}
        {view && <><p>{view.planning_seconds.toFixed(3)} s of planning · {view.generation_requests} provider requests</p><Table rows={view.attempts}/></>}
      </Details>
      <Details title="Configure cleaning strategies">
        <JsonInput label="Reviewed recipe JSON array" value={recipes} change={setRecipes}/>
        <p className="muted">Use the finding ID and positional column IDs. For a reviewed calculated column, use the derive_column tool with operator-feature as the finding ID.</p>
        <div className="toolbar">
          <label className="field">Affected record budget<input type="number" min={2} max={5000} value={budget} onChange={event => setBudget(event.target.valueAsNumber)}/></label>
          <label className="field">Maximum cleaning passes<input type="number" min={1} max={12} disabled={Boolean(parent)} value={iterations} onChange={event => setIterations(event.target.valueAsNumber)}/></label>
          <Button variant="preview" aria-expanded={showStrategies} onClick={() => setShowStrategies(!showStrategies)}>{showStrategies ? 'Hide' : 'Load'} strategies and parameter schemas</Button>
        </div>
        {showStrategies && <><QueryState query={strategies}/><QueryState query={capabilities}/>
          {strategies.data && <Coverage data={strategies.data} select={finding => {
            setRecipeFinding(finding)
            setTool((finding.tools as string[] | undefined)?.[0] ?? '')
          }}/>}
          <label className="field">Tool schema<select value={tool} onChange={event => setTool(event.target.value)}><option value="">Choose a tool</option>
            {capabilities.data?.tools.map(item => <option key={item.id}>{item.id}</option>)}</select></label>
          {tool && <Evidence data={capabilities.data?.tools.find(item => item.id === tool)}/>}
          {recipeFinding && <div className="toolbar"><p>Selected finding {String(recipeFinding.id)}</p>
            <Button disabled={!(recipeFinding.tools as string[] | undefined)?.includes(tool) || action.busy} onClick={() =>
              void action.act(async () => {
                const list: unknown = JSON.parse(recipes)
                if (!Array.isArray(list)) throw new Error('Enter a JSON array before adding a strategy.')
                setRecipes(JSON.stringify([...list, {id:'reviewed-' + (list.length + 1),issue_id:recipeFinding.id,tool,
                  columns:recipeFinding.column_id ? [recipeFinding.column_id] : [],parameters:{}}],null,2))
              },false)}>Add strategy draft</Button></div>}</>}
      </Details>
      <div className="toolbar"><Button variant="primary" disabled={!canPlan} loading={action.busy} onClick={() => void action.act(async () => {
        const parsed: unknown = JSON.parse(recipes)
        if (!Array.isArray(parsed)) throw new Error('Enter a JSON array of reviewed recipes.')
        const next = await post<Run>(path + '/plans', { mode: parent && mode === 'mock' ? 'manual' : mode,
          confirm_live: Boolean(confirm && providers.data?.live_enabled && mode === 'auto'), recipes: parsed,
          parent_run_id: parent?.id ?? null, affected_record_limit: budget, iteration_limit: iterations })
        setConfirm(false)
        chooseRun(next.id)
        if (parent) navigate('/recommendations', {replace:true})
      })}><Sparkles size={16}/> {parent ? 'Generate Next Cleaning Plan' : 'Generate Recommendations'}</Button>
      {view && <Link className={buttonClass()} to="/cleaning">Open Cleaning Workspace</Link>}</div>
      <Alert error={action.error}/>
    </Panel>
    <Activity run={run}/><QueryState query={plan}/><QueryState query={memory}/>
    {view && <>
      <Metrics items={[[ 'Planning source', labels[view.planning_source] ?? words(view.mode)],['Proposed operations',view.plan.length],
        ['Require approval',view.requests.length],['Deferred or review decisions',view.decisions.filter(item => !item.tool).length],
        ['Affected record references',view.previews.reduce((sum, item) => sum + item.affected_rows,0)]]}/>
      <Panel title="Proposed operations"><SearchTable rows={view.previews} fields={[[ 'operation_id','Operation'],['tool','Tool'],['risk','Risk'],['affected_rows','Affected records'],['approval_required','Approval required']]}/></Panel>
      <Panel title="Finding-to-tool coverage"><Coverage data={view.findings}/></Panel>
      <Details title="Recorded planning decisions"><SearchTable rows={view.decisions} fields={[[ 'issue_id','Finding'],['tool','Tool'],['strategy','Strategy'],['rationale','Reason']]}/></Details>
    </>}
    {memory.data && <Panel title="Applicable memory rules"><Table rows={memory.data.matches}/></Panel>}
  </>
}
export function Cleaning() {
  const { run } = useWorkspace()
  return run ? <CleaningRun run={run} key={run.id + ':' + run.revision}/> : <Empty><Link to="/recommendations">Generate a cleaning plan first.</Link></Empty>
}
function CleaningRun({run}: {run:Run}) {
  const plan = useApi<Plan>(run.revision && !activeJob(run.state) ? runPath(run, '/plan') : undefined)
  const terminal = ['completed','rolled_back','needs_review','failed','interrupted'].includes(run.state)
  const history = useApi<History>(terminal && run.ledger_id ? runPath(run, '/validation') : undefined)
  const findings = useApi<Record<string,Row>>(run.state === 'completed' ? runPath(run, '/findings') : undefined)
  const [operation,setOperation] = useState('')
  const [confirm,setConfirm] = useState(false)
  const [restore,setRestore] = useState(false)
  const action = useAction()
  const view = plan.data
  const selected = view?.plan.find(item => item.id === operation) ?? view?.plan[0]
  const preview = view?.previews.find(item => item.operation_id === selected?.id)
  const request = view?.requests.find(item => item.operation_id === selected?.id)
  const waiting = view?.requests.filter(item => !view.reviews.some(review => review.operation === item.operation_id && review.decision === 'approve')).length ?? 0
  const decision = view?.reviews.find(item => item.operation === selected?.id)?.decision
  const enabled = reviewable(run)
  const revision = run.revision
  const validation = history.data?.validation[0]
  const execution = history.data?.execution[0]
  const outcomes = Object.entries(execution?.statuses ?? {}).map(([operation_id, status]) => ({operation_id, status}))
  return <>
    <QueryState query={plan}/><QueryState query={history}/><QueryState query={findings}/><Alert error={action.error}/>
    {activeJob(run.state) && <Activity run={run}/>}
    {view && <>
      <Metrics items={[[ 'Proposed operations',view.plan.length],['Required approvals',view.requests.length],['Pending reviews',enabled ? waiting : 0],
        ['Affected record references',view.previews.reduce((sum,item) => sum + item.affected_rows,0)]]}/>
      <Panel title="Operations"><SearchTable label="Search operations" rows={view.plan.map(item => {
        const evidence = view.previews.find(entry => entry.operation_id === item.id)
        return {...item, tool:words(item.tool), risk:evidence?.risk, affected:evidence?.affected_rows,
          approval:view.reviews.find(review => review.operation === item.id)?.decision ?? (evidence?.approval_required ? 'Pending' : 'Plan confirmation')}
      })} fields={[[ 'id','Operation'],['tool','Tool'],['risk','Risk'],['affected','Affected records'],['approval','Approval']]}
        rowAction={item => setOperation(String(item.id))}/></Panel>
      {selected && <Panel title={words(selected.tool)} tools={<Badge value={preview?.risk}/>}>
        <Table rows={[selected]} fields={[[ 'id','Operation'],['issues','Source findings'],['depends_on','Dependencies']]}/>
        {preview && <><h3>Before and after</h3><Table fields={[[ 'row','Source row'],['column','Column'],['before','Before'],['after','After'],['retained','Retained row']]}
          rows={preview.evidence.map(item => ({...item, row:sourceRow(item.row_id), column:view.column_names[String(item.column_id)] || item.column_id, retained:sourceRow(item.retained_row_id)}))}/>
          <p className="muted">Source row numbering includes headers. Sensitive contents stay masked.</p></>}
        <Details title="Reviewed parameters and validation evidence"><Evidence data={{ parameters:selected.reviewed_parameters, preview, approval:request }}/></Details>
        {request ? <p>Operation approval: <Badge value={decision ?? 'pending'}/></p>
          : preview?.risk === 'low' && <p>Policy classifies this operation as low risk. Confirmation of the reviewed plan covers it.</p>}
        {enabled && <div className="toolbar"><Button variant="success" disabled={!request || decision === 'approve' || action.busy}
          onClick={() => void action.act(() => post(runPath(run,'/operations/' + encodeURIComponent(selected.id) + '/review'), {revision, decision:'approve'}))}><Check/> Approve operation</Button>
          <Button variant="destructive" disabled={action.busy} onClick={() => void action.act(() => post(runPath(run,'/operations/' + encodeURIComponent(selected.id) + '/review'), {revision, decision:'reject'}))}><X/> Reject operation</Button></div>}
      </Panel>}
      {enabled && <Panel title="Execute reviewed plan"><label className="check"><input type="checkbox" checked={confirm} onChange={event => setConfirm(event.target.checked)}/>
        Execute this exact reviewed plan on a working copy</label>
        <Button variant="primary" disabled={!confirm || waiting > 0 || action.busy || !revision} onClick={() => void action.act(async () => {
          setConfirm(false)
          await post(runPath(run,'/execute'), { revision, confirm:true })
        })}><Play size={16}/> Execute Cleaning</Button>
      </Panel>}
    </>}
    {terminal && <Panel title="Execution and validation">
      <Badge value={run.state}/>
      {execution && <><Metrics items={[[ 'Successful operations',outcomes.filter(row => row.status === 'success').length],
        ['Failed operations',outcomes.filter(row => row.status === 'failure').length],['Corrected cells',execution.changed_cells as number],['Removed records',execution.removed_rows as number],
        ['Execution duration',typeof execution.seconds === 'number' ? execution.seconds.toFixed(3) + ' s' : 'N/A']]}/>
        <Table rows={outcomes} fields={[[ 'operation_id','Operation'],['status','Status']]}/></>}
      {validation && <><Metrics items={[[ 'Resolved',validation.resolved as number],['Remaining',validation.remaining as number],['Introduced',validation.introduced as number]]}/><Evidence data={validation}/></>}
      {history.data?.rollback?.availability === 'session_only' && run.state === 'completed' ? <><label className="check">
        <input type="checkbox" checked={restore} onChange={event => setRestore(event.target.checked)}/> Confirm restoration of the live working snapshot</label>
        <Button variant="warning" disabled={!restore || action.busy} onClick={() => void action.act(() => post(runPath(run,'/rollback'), { revision, confirm:true }))}><RotateCcw/> Restore working snapshot</Button></>
        : <p className="muted">Rollback requires an available snapshot in the same running backend session.</p>}
      <div className="toolbar">{history.data?.follow_up_available && <Link className={buttonClass('primary')} to={'/recommendations?from=' + run.id}>Generate Next Cleaning Plan</Link>}
        {run.state === 'completed' && <Link className={buttonClass()} to="/reports">View reports</Link>}
        {run.state !== 'completed' && run.state !== 'rolled_back' && <><Link className={buttonClass()} to="/explain">Inspect recorded outcome</Link>
          <Link className={buttonClass()} to="/recommendations">Prepare a fresh plan</Link></>}</div>
    </Panel>}
    {findings.data && <Panel title="Remaining and introduced findings"><Coverage data={findings.data}/></Panel>}
  </>
}
