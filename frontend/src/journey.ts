import type { JourneyInput } from '@/types'

export function newJourney(): JourneyInput {
  return {
    origin: '',
    address: '',
    mode: '智能推荐',
    priority: '综合推荐',
    returning: false,
    allow_drive: false,
    no_stay: false,
    parking: '',
    people: 1,
    guests: 1,
    rooms: 1,
    extras: 0,
    leave: null,
    latest: null,
    back_after: null,
    back_by: null,
    from_station: '',
    to_station: '',
    from_code: '',
    to_code: '',
    out_id: '',
    back_id: '',
    outbound: null,
    inbound: null,
    stay: null,
  }
}

export function cleanJourney(value: JourneyInput) {
  const j: JourneyInput = JSON.parse(JSON.stringify(value))
  for (const key of ['leave', 'latest', 'back_after', 'back_by'] as const) j[key] ||= null
  if (j.stay) {
    j.stay.checkin ||= null
    j.stay.checkout ||= null
  }
  if (!j.returning) {
    j.inbound = null
    j.back_id = ''
    j.back_after = j.back_by = null
  }
  if (j.no_stay) j.stay = null
  j.extras ||= 0
  return j
}
