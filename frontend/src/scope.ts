import { createContext, useContext } from 'react'
import type { Dataset, Run } from './api'

export interface Scope {
  dataset?: Dataset; run?: Run; datasets: Dataset[]; runs: Run[]
  chooseDataset: (id: string) => void; chooseRun: (id: string) => void
}
export const Workspace = createContext<Scope | null>(null)
export function useWorkspace() {
  const scope = useContext(Workspace)
  if (!scope) throw new Error('Workspace context is unavailable.')
  return scope
}
export const runPath = (run: Run, path = '') => `/runs/${run.id}${path}?dataset_id=${run.dataset_id}`
