import type { JourneyInput } from '@/types'

export function newJourney(): JourneyInput {
  return {
    arrival_time: '',
    departure_time: '',
    arrival_place: '',
    departure_place: '',
    no_stay: false,
    people: 1,
    guests: 1,
    rooms: 1,
    stay: null,
  }
}

export function cleanJourney(value: JourneyInput) {
  // 旧会话只保留当前表单支持的字段。
  const j = newJourney()
  for (const key of Object.keys(j) as (keyof JourneyInput)[]) {
    if (key in value) Object.assign(j, { [key]: value[key] })
  }
  if (j.stay) {
    j.stay = { ...j.stay, checkin: j.stay.checkin || null, checkout: j.stay.checkout || null }
  }
  if (j.no_stay) j.stay = null
  return j
}

export function validateStay(value: JourneyInput, start: string, end: string) {
  if (
    !value.no_stay &&
    (!value.guests || !value.rooms || value.rooms > value.guests || value.guests > value.people)
  )
    return '请检查同行人数、住宿人数和房间数。'
  if (!value.arrival_time || !value.departure_time) return '请填写抵达时间和离开时间。'
  if (start === end) {
    if (value.departure_time <= value.arrival_time) return '离开时间必须晚于抵达时间。'
    if (!value.no_stay && !value.stay) return '同日游请勾选无需住宿，凌晨到店请填写已确认的前一晚住宿。'
  } else if (value.no_stay) return '无需住宿仅适用于同日抵达并离开。'
  return ''
}
