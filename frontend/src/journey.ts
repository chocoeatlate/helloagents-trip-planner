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
    extras: 0,
    stay: null,
  }
}

export function cleanJourney(value: JourneyInput) {
  const j: JourneyInput = JSON.parse(JSON.stringify(value))
  if (j.stay) {
    j.stay.checkin ||= null
    j.stay.checkout ||= null
  }
  if (j.no_stay) j.stay = null
  j.extras ||= 0
  return j
}

export function validateStay(value: JourneyInput, start: string, end: string) {
  if (!value.arrival_time || !value.departure_time) return '请填写抵达时间和离开时间。'
  if (start === end) {
    if (value.departure_time <= value.arrival_time) return '离开时间必须晚于抵达时间。'
    if (!value.no_stay && !value.stay) return '同日游请勾选无需住宿，凌晨到店请填写已确认的前一晚住宿。'
  } else if (value.no_stay) return '无需住宿仅适用于同日抵达并离开。'
  return ''
}
