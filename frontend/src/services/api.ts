import axios from 'axios'
import type { PhotoCredit, TripFormData, TripPlan, TripPlanResponse } from '@/types'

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

/**
 * 生成旅行计划
 */
export async function generateTripPlan(formData: TripFormData): Promise<TripPlanResponse> {
  try {
    const response = await apiClient.post<TripPlanResponse>('/api/trip/plan', formData, { timeout: 360000 })
    return response.data
  } catch (error: any) {
    console.error('生成旅行计划失败:', error)
    const detail = error.response?.data?.detail
    const validationMessage = Array.isArray(detail) ? detail[0]?.msg?.replace(/^Value error, /, '') : detail
    throw new Error(validationMessage || error.message || '生成旅行计划失败')
  }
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
    const { data } = await apiClient.post<TripPlanResponse>('/api/trip/review', plan)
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


export async function replanTrip(plan: TripPlan, changes: string, budget: number | null): Promise<TripPlan> {
  try {
    const { data } = await apiClient.post<TripPlanResponse>('/api/trip/replan',
      { plan, changes, budget_limit: budget }, { timeout: 360000 })
    if (!data.success || !data.data) throw new Error(data.message)
    return data.data
  } catch (error: any) {
    const detail = error.response?.data?.detail
    throw new Error(typeof detail === 'string' ? detail : '重新规划失败，请检查修改要求后重试')
  }
}
