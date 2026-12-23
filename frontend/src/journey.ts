import type { Attraction, JourneyInput, Preferences, TravelLeg } from '@/types'

// 历史行程可能在本地时刻后带有时区，界面统一显示北京时间到分钟。
export function formatTripTime(stamp: string) {
  return stamp.slice(0, 16).replace('T', ' ')
}

export function newJourney(): JourneyInput {
  return {
    arrival_time: '',
    departure_time: '',
    arrival_place: '',
    departure_place: '',
    arrival_id: '',
    departure_id: '',
    no_stay: false,
    people: 1,
    guests: 1,
    rooms: 1,
  }
}

export function cleanJourney(value: JourneyInput) {
  // 旧会话只保留当前表单支持的字段。
  const j = newJourney()
  for (const key of Object.keys(j) as (keyof JourneyInput)[]) {
    if (key in value) Object.assign(j, { [key]: value[key] })
  }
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
    if (!value.no_stay) return '同日游无需住宿。'
  } else if (value.no_stay) return '无需住宿仅适用于同日抵达并离开。'
  return ''
}

export function preferences(input?: Partial<Preferences>): Preferences {
  return {
    travelers: [...(input?.travelers ?? [])],
    transportation: input?.transportation || '公共交通',
    accommodation: input?.accommodation || '经济型酒店',
    preferences: [...(input?.preferences ?? [])],
    custom: {
      travelers: '',
      transportation: '',
      accommodation: '',
      preferences: '',
      charter_daily: null,
      ...input?.custom,
    },
  }
}

export function charter(input: Preferences) {
  return (
    input.transportation === '包车' ||
    (input.transportation === '其他' && /包车|包一辆|带司机租车/.test(input.custom.transportation))
  )
}

export function preparePreferences(input: Preferences, noStay: boolean) {
  const p = preferences(input)
  if (p.transportation !== '其他') p.custom.transportation = ''
  if (p.accommodation !== '其他' || noStay) p.custom.accommodation = ''
  if (noStay) p.accommodation = '无需住宿'
  if (!charter(p)) p.custom.charter_daily = null
  return p
}

export function checkPreferences(p: Preferences, noStay: boolean) {
  if (p.transportation === '其他' && !p.custom.transportation.trim()) return '请填写其他市内交通方式。'
  if (!noStay && p.accommodation === '其他' && !p.custom.accommodation.trim()) return '请填写其他住宿偏好。'
  if (charter(p) && p.custom.charter_daily != null && p.custom.charter_daily <= 0)
    return '请填写正数包车报价，未知时留空。'
  return ''
}

export function legPrice(leg: TravelLeg) {
  if (leg.mode === '包车') return '按日计费'
  if (leg.cost == null) return '待核价'
  return '¥' + leg.cost + (['打车', '自驾'].includes(leg.mode) ? '/车' : '/人')
}

export function routeCost(legs: TravelLeg[], people: number) {
  if (legs.some((l) => l.mode === '包车')) return '包车按日计入费用明细'
  const known = legs.filter((l) => l.cost != null)
  if (!known.length && legs.length) return '路费待核价'
  const amount = known.reduce(
    (s, l) => s + (l.cost ?? 0) * (['自驾', '打车'].includes(l.mode) ? (l.vehicles ?? 1) : people),
    0,
  )
  return (
    (known.length === legs.length ? '全团路段合计' : '已核算路费（另有待核价）') +
    ' ¥' +
    Number(amount.toFixed(2))
  )
}

export function hasCurrentPhoto(city: string, attraction: Pick<Attraction, 'name' | 'official_name' | 'photo_verified' | 'photo_revision'>) {
  const name = (attraction.official_name || attraction.name).normalize('NFKC')
    .replace(/[\s()·・-]+/g, '').toLowerCase().replace(/^上海市?/, '')
  const isBund = city.trim().replace(/市$/, '') === '上海' &&
    /^(外滩(风景区|景区|万国建筑(博览)?群)?|万国建筑博览群|thebund|bund)$/.test(name)
  return Boolean(attraction.photo_verified && attraction.photo_revision === (isBund ? 3 : 2))
}
