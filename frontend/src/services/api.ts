import axios from 'axios'
import type { Preferences, Pace, HubPrompt, JourneyInput, PhotoCredit, TripFormData, TripPlan, TripPlanResponse } from '@/types'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120000, // 2分钟超时
  headers: {
    'Content-Type': 'application/json'
  }
})

// 每次请求独占一个进度流。后端重排期间只有 checking 状态，不传中间稿或复核意见。
const stages = {
  searching: { percent: 20, text: '正在查询地点和天气' },
  planning: { percent: 50, text: '正在规划行程' },
  checking: { percent: 85, text: '行程正在校验' }
} as const

type ProgressHandler = (percent: number, text: string) => void
type PlanEvent = { hub?: HubPrompt, stage?: keyof typeof stages, result?: TripPlanResponse, error?: string }

async function streamPlan(
  action: 'plan' | 'replan', payload: object, onProgress: ProgressHandler, signal: AbortSignal, days: number
): Promise<TripPlan> {
  // 后端按行程天数限时。另留 10 秒接收终态，防止代理丢包或只剩心跳时一直等待。
  const controller = new AbortController()
  const cancel = () => controller.abort()
  if (signal.aborted) cancel()
  signal.addEventListener('abort', cancel, { once: true })
  const seconds = Math.min(300, 90 + 15 * (Math.max(1, days) - 1)) + 10
  const timer = setTimeout(cancel, seconds * 1000)
  try {
    return await readPlan(action, payload, onProgress, controller.signal)
  } catch (error) {
    if (controller.signal.aborted && !signal.aborted) {
      throw new Error('未能及时收到完整行程，请检查连接后按原条件重试。')
    }
    throw error
  } finally {
    clearTimeout(timer)
    signal.removeEventListener('abort', cancel)
  }
}

async function readPlan(
  action: 'plan' | 'replan', payload: object, onProgress: ProgressHandler, signal: AbortSignal
): Promise<TripPlan> {
  const unavailable = '与规划服务的连接已中断，请稍后再试。'
  // 已复核的行程先展示，沿用结果页的分批配图和导出前等待流程。
  const response = await fetch(API_BASE_URL.replace(/\/$/, '') + '/api/trip/' + action + '/stream?defer_photos=true', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal
  }).catch(() => { throw new Error(unavailable) })

  if (!response.ok || !response.body) {
    const data = await response.json().catch(() => null)
    if (data?.detail?.hub) throw Object.assign(new Error(data.detail.message), { hub: data.detail.hub })
    throw new Error(response.status === 422 ? inputError(data?.detail) : unavailable)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read().catch(() => { throw new Error(unavailable) })
      pending += decoder.decode(value, { stream: !done })
      const lines = pending.split('\n')
      pending = done ? '' : lines.pop()!
      for (const line of lines) {
        if (!line.trim()) continue
        let event: PlanEvent
        try {
          event = JSON.parse(line)
        } catch {
          throw new Error(unavailable)
        }
        if (event.error) throw Object.assign(new Error(event.error), { hub: event.hub })
        if (event.stage && stages[event.stage]) {
          const { percent, text } = stages[event.stage]
          onProgress(percent, text)
        }
        if (event.result?.success && event.result.data?.days.length) {
          onProgress(100, '行程已生成')
          return event.result.data
        }
      }
      if (done) throw new Error(unavailable)
    }
  } finally {
    reader.releaseLock()
  }
}

export function generateTripPlan(form: TripFormData, onProgress: ProgressHandler, signal: AbortSignal) {
  return streamPlan('plan', form, onProgress, signal, form.travel_days)
}

export function replanTrip(plan: TripPlan, changes: string, budget: number | null,
                           onProgress: ProgressHandler, signal: AbortSignal, journey?: JourneyInput, settings?: Preferences, pace?: Pace) {
  return streamPlan('replan', { plan, changes, budget_limit: budget, journey, ...settings, pace }, onProgress, signal, plan.days.length)
}

/**
 * 健康检查
 */
export async function healthCheck(): Promise<any> {
  try {
    const response = await apiClient.get('/health')
    return response.data
  } catch (error: any) {
    console.error('健康检查失败:', error)
    throw new Error(error.message || '健康检查失败')
  }
}

export async function reviewTrip(plan: TripPlan): Promise<TripPlan> {
  try {
    const { data } = await apiClient.post<TripPlanResponse>('/api/trip/review', plan, {timeout: plan.journey ? 300000 : 120000})
    if (!data.data) throw new Error(data.message)
    return data.data
  } catch (error: any) {
    const detail = error.response?.data?.detail
    throw new Error(Array.isArray(detail) ? '请检查游览时间和行程内容' : detail || '路线核算失败，请重试')
  }
}

export default apiClient

export async function getAttractionPhotos(city: string, name: string, exclude = "", retry = false): Promise<{ photos: string[], credit?: PhotoCredit }> {
  const { data } = await apiClient.get('/api/poi/photo', { params: { city, name, exclude, retry } })
  return { photos: data.data?.photo_urls ?? [], credit: data.data?.credit ?? undefined }
}

export async function getAlternativePhoto(city: string, name: string, exclude: string[]) {
  const params = new URLSearchParams({ city, name })
  for (const url of exclude) params.append('exclude', url)
  const { data } = await apiClient.get('/api/poi/photo/alternative', { params })
  return {
    photos: (data.data?.photo_urls ?? []) as string[],
    credit: (data.data?.credit ?? undefined) as PhotoCredit | undefined,
  }
}

function inputError(detail: any): string {
  if (typeof detail === 'string') return detail
  const first = detail?.[0]
  if (first?.loc?.includes('arrival_time') || first?.loc?.includes('departure_time')) return '请填写具体抵达与离开时刻。'
  if (first?.msg?.startsWith('Value error, ')) return first.msg.slice(13)
  return '请检查抵离时刻、人数和住宿信息，填写完整后再试。'
}

export async function exportAsset(path: '/api/poi/photo/export' | '/api/map/export', params: Record<string, string | number>): Promise<Blob> {
  const { data } = await apiClient.get<Blob>(path, { params, responseType: 'blob', timeout: 15000 })
  if (!data.type.startsWith('image/')) throw new Error('无法读取导出图片')
  return data
}
