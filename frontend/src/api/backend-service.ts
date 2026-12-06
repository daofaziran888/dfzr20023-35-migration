import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult, EntryRow, HandoverBriefing, LegacyComparison, OverviewResult, PageResult,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  options: { operator?: string; remark?: string } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...options }),
  })
  return await response.json()
}

export async function loadBriefing(legacyId: number): Promise<HandoverBriefing> {
  const response = await request(`/api/handover/legacy/${legacyId}/briefing`)
  if (!response.ok) throw new Error('班表交接结论读取失败')
  const payload = await response.json()
  return payload.briefing as HandoverBriefing
}

export async function loadComparison(legacyId: number): Promise<LegacyComparison> {
  const response = await request(`/api/handover/legacy/${legacyId}/compare`)
  if (!response.ok) throw new Error('旧班表原文对照读取失败')
  return (await response.json()) as LegacyComparison
}

export async function migrateLegacy(legacyId: number): Promise<ActionResult> {
  const response = await request(`/api/handover/legacy/${legacyId}/migrate`, { method: 'POST' })
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail ?? '班表迁移失败')
  return { ok: payload.ok, message: payload.message }
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
