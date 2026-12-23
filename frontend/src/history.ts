import type { TripPlan } from './types/index'

export interface SavedTrip {
  id: string
  savedAt: string
  plan: TripPlan
}

const key = 'trip-planner.history.v1'
const limit = 8
let current: string | undefined

try {
  // 清理旧版跨会话保存的记录。新记录随当前标签页的会话保存。
  localStorage.removeItem(key)
} catch {
  // 持久存储被禁用时，仍可尝试使用标签页会话存储。
}

// 开启历史快照时，跳过损坏或不兼容的记录。
function valid(plan: TripPlan): boolean {
  const j = plan?.journey
  const req = plan?.original_request
  const stamp = (s: string) => typeof s === 'string' && Number.isFinite(Date.parse(s))
  const list = (v: unknown) => Array.isArray(v) && v.every((x) => x && typeof x === 'object')
  return !!(
    plan &&
    j &&
    req?.journey &&
    typeof plan.city === 'string' &&
    plan.city &&
    req.city === plan.city &&
    stamp(plan.start_date) &&
    stamp(plan.end_date) &&
    stamp(j.arrival) &&
    stamp(j.departure) &&
    stamp(j.generated) &&
    stamp(j.deadline) &&
    [j.arrival_place, j.departure_place].every((p) => !p || (p.name && p.location)) &&
    list(j.costs?.lines) &&
    Array.isArray(j.costs.unknown) &&
    Number.isFinite(j.costs.subtotal) &&
    Array.isArray(j.notes) &&
    list(j.events) &&
    j.events.every(
      (e) =>
        stamp(e.start) &&
        stamp(e.end) &&
        (!e.leg || (Number.isFinite(e.leg.distance_m) && list(e.leg.rides))),
    ) &&
    Array.isArray(req.travelers) &&
    Array.isArray(plan.adjustments) &&
    list(plan.weather_info) &&
    list(plan.days) &&
    plan.days.length === req.travel_days &&
    plan.days.length > 0 &&
    plan.days.every(
      (d) =>
        stamp(d.date) &&
        list(d.legs) &&
        list(d.meals) &&
        list(d.attractions) &&
        (!d.hotel || d.hotel.location) &&
        d.legs.every((l) => list(l.rides)) &&
        d.attractions.every(
          (a) =>
            !!a.name &&
            !!a.location &&
            (!a.photos || (Array.isArray(a.photos) && a.photos.every((u) => typeof u === 'string'))),
        ) &&
        d.meals.every((m) => list(m.restaurants)),
    )
  )
}

function parseHistory(raw: string | null): SavedTrip[] {
  try {
    const data = JSON.parse(raw || '[]')
    if (!Array.isArray(data)) return []
    return data
      .filter((row) => {
        try {
          return (
            typeof row.id === 'string' &&
            typeof row.savedAt === 'string' &&
            Number.isFinite(Date.parse(row.savedAt)) &&
            valid(row.plan)
          )
        } catch {
          return false
        }
      })
      .slice(0, limit)
  } catch {
    return []
  }
}

export function readHistory(): SavedTrip[] {
  try {
    return parseHistory(sessionStorage.getItem(key))
  } catch {
    return []
  }
}

export function deleteTrip(id: string): boolean {
  try {
    const entries = readHistory()
    const kept = entries.filter((r) => r.id !== id)
    if (kept.length === entries.length) return false
    if (kept.length) sessionStorage.setItem(key, JSON.stringify(kept))
    else sessionStorage.removeItem(key)
    return true
  } catch {
    return false
  }
}

export function openTrip(plan: TripPlan) {
  current = JSON.stringify(plan)
  try {
    sessionStorage.setItem('tripPlan', current)
  } catch {
    try {
      sessionStorage.removeItem('tripPlan')
    } catch {
      /* 仍可在当前页面使用 */
    }
  }
}

export function currentTrip(): TripPlan | null {
  try {
    const plan = JSON.parse(current || sessionStorage.getItem('tripPlan') || 'null')
    return valid(plan) ? plan : null
  } catch {
    return null
  }
}

export function saveTrip(plan: TripPlan): boolean {
  openTrip(plan)
  try {
    if (!valid(plan)) return false
    const savedAt = new Date().toISOString()
    const row = { id: crypto.randomUUID(), savedAt, plan }
    const entries = [
      row,
      ...parseHistory(sessionStorage.getItem(key)).filter((r) => JSON.stringify(r.plan) !== current),
    ].slice(0, limit)
    while (entries.length) {
      try {
        const data = JSON.stringify(entries)
        if (data.length <= 1_900_000) {
          sessionStorage.setItem(key, data)
          return true
        }
      } catch (e) {
        if ((e as Error).name !== 'QuotaExceededError') return false
      }
      entries.pop()
    }
  } catch {
    return false
  }
  return false
}
