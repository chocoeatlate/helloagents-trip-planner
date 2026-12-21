import axios from 'axios'
import type { JourneyInput, SearchResults, PhotoCredit, TripFormData, TripPlan, TripPlanResponse } from '@/types'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120000, // 2分钟超时
  headers: {
    'Content-Type': 'application/json'
  }
})

// 请求拦截器
apiClient.interceptors.request.use(
  (config) => {
    console.log('发送请求:', config.method?.toUpperCase(), config.url)
    return config
  },
  (error) => {
    console.error('请求错误:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器
apiClient.interceptors.response.use(
  (response) => {
    console.log('收到响应:', response.status, response.config.url)
    return response
  },
  (error) => {
    console.error('响应错误:', error.response?.status, error.message)
    return Promise.reject(error)
  }
)

// 每次请求独占一个进度流。后端重排期间只有 checking 状态，不传中间稿或复核意见。
const stages = {
  searching: { percent: 20, text: '正在查询地点和天气' },
  planning: { percent: 50, text: '正在规划行程' },
  checking: { percent: 85, text: '行程正在校验' }
} as const

type ProgressHandler = (percent: number, text: string) => void
type PlanEvent = { stage?: keyof typeof stages, result?: TripPlanResponse, error?: string }

async function streamPlan(
  action: 'plan' | 'replan', payload: object, onProgress: ProgressHandler, signal: AbortSignal
): Promise<TripPlan> {
  const unavailable = '与规划服务的连接已中断，请稍后再试。'
  const response = await fetch(API_BASE_URL.replace(/\/$/, '') + '/api/trip/' + action + '/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal
  }).catch(() => { throw new Error(unavailable) })

  if (!response.ok || !response.body) {
    const data = await response.json().catch(() => null)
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
        if (event.error) throw new Error(event.error)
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
  return streamPlan('plan', form, onProgress, signal)
}

export function replanTrip(plan: TripPlan, changes: string, budget: number | null,
                           onProgress: ProgressHandler, signal: AbortSignal, journey?: JourneyInput) {
  return streamPlan('replan', { plan, changes, budget_limit: budget, journey }, onProgress, signal)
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

export async function getAttractionPhotos(city: string, name: string): Promise<{ photos: string[], credit?: PhotoCredit }> {
  const { data } = await apiClient.get('/api/poi/photo', { params: { city, name } })
  return { photos: data.data?.photo_urls ?? [], credit: data.data?.credit ?? undefined }
}

function inputError(detail: any): string {
  if (typeof detail === 'string') return detail
  const first = detail?.[0]
  if (first?.loc?.includes('confirmed')) return '请核对已填的班次日期、时刻和直达信息，并勾选确认。'
  if (first?.loc?.includes('journey') && first.loc.includes('origin')) return '请填写完整的出发城市和出发站或机场名称。'
  if (first?.msg?.startsWith('Value error, ')) return first.msg.slice(13)
  return '请检查日期、人数和预订信息，填写完整后再试。'
}

export async function transportOptions(form: TripFormData) {
  try {
    return (await apiClient.post<SearchResults>('/api/trip/transport', form)).data
  } catch (err: any) {
    throw new Error(inputError(err.response?.data?.detail))
  }
}
