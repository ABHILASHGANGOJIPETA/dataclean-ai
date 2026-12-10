import { describe, expect, it, vi } from 'vitest'
import { activeJob, get, post, url } from './api'
import { sourceRow, score } from './ui'

describe('workspace contracts', () => {
  it('encodes scope and search fields independently', () => {
    expect(url('/runs', {dataset_id:'one',search:'a&b',offset:0,history:false, tool:''}))
      .toBe('/runs?dataset_id=one&search=a%26b&offset=0&history=false')
  })
  it('only polls running jobs, including export evaluation', () => {
    expect(['profiling','planning','executing','evaluating'].every(activeJob)).toBe(true)
    expect(['awaiting_approval','preview_ready','completed','failed','interrupted','rolled_back'].some(activeJob)).toBe(false)
  })
  it('keeps unassessed score distinct from a measured zero and interprets source rows', () => {
    expect(score(null)).toBe('N/A')
    expect(score(0)).toBe('0.0%')
    expect(sourceRow('synthetic:csv:r28')).toBe('28')
  })
  it('uses the workspace client header and surfaces safe API errors', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({state:'profile_ready'}))
      .mockResolvedValueOnce(Response.json({error:{message:'Approve the current plan.'}},{status:409}))
    vi.stubGlobal('fetch',fetch)
    try {
      await expect(get('/datasets/demo')).resolves.toEqual({state:'profile_ready'})
      const payload = {revision:'version',confirm:true}
      await expect(post('/runs/demo/execute',payload)).rejects.toThrow('Approve the current plan.')
      expect(fetch).toHaveBeenLastCalledWith('/api/runs/demo/execute',{
        method:'POST', headers:{'X-DataClean-Client':'workspace','Content-Type':'application/json'}, body:JSON.stringify(payload),
      })
    } finally { vi.unstubAllGlobals() }
  })
})
