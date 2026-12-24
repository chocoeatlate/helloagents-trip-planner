import test, { beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import { saveTrip, readHistory, openTrip, currentTrip, deleteTrip } from '../src/history.ts'

function storage() {
  const entries = new Map()
  return {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: (key) => entries.delete(key),
    entries,
  }
}
beforeEach(() => {
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage() })
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: storage() })
})
function plan(city) {
  const arrival = '2027-01-11T12:00',
    departure = '2027-01-11T13:00'
  const date = arrival.slice(0, 10)
  return {
    city,
    start_date: date,
    end_date: date,
    weather_info: [],
    adjustments: [],
    original_request: {
      city,
      travel_days: 1,
      travelers: [],
      journey: { arrival_time: '12:00', departure_time: '13:00', people: 1 },
    },
    journey: {
      arrival,
      departure,
      generated: arrival,
      deadline: departure,
      notes: [],
      events: [],
      costs: { lines: [], subtotal: 0, unknown: [] },
    },
    days: [{ date, legs: [], meals: [], attractions: [] }],
  }
}
test('opens independent snapshots, avoids duplicates, and deletes one entry', () => {
  const first = plan('苏州')
  assert.equal(saveTrip(first), true)
  first.days[0].date = 'changed'
  assert.equal(saveTrip(plan('杭州')), true)
  saveTrip(plan('杭州'))
  const records = readHistory()
  assert.equal(records.length, 2)
  assert.equal(records[1].plan.days[0].date, '2027-01-11')
  assert.ok(Date.parse(records[0].savedAt))
  openTrip(records[1].plan)
  assert.equal(currentTrip().city, '苏州')
  assert.equal(deleteTrip(records[0].id), true)
  assert.deepEqual(
    readHistory().map((v) => v.plan.city),
    ['苏州'],
  )
})
test('keeps the entire tab history in newest-first order across reloads', async () => {
  const cities = Array.from({ length: 50 }, (_, n) => '城市' + n)
  for (const city of cities) assert.equal(saveTrip(plan(city)), true)
  const reloaded = await import('../src/history.ts?many-trips')
  assert.deepEqual(reloaded.readHistory().map((row) => row.plan.city), cities.reverse())
})
test('retains large histories while the browser has space', () => {
  const large = plan('西安')
  large.journey.notes.push('x'.repeat(1_900_000))
  assert.equal(saveTrip(large), true)
  assert.equal(saveTrip(plan('重庆')), true)
  assert.deepEqual(readHistory().map((row) => row.plan.city), ['重庆', '西安'])
})
test('never evicts older trips to fit a new one when storage is full', () => {
  saveTrip(plan('杭州'))
  saveTrip(plan('南京'))
  const write = sessionStorage.setItem
  sessionStorage.setItem = (key, value) => {
    if (key !== 'tripPlan' && JSON.parse(value).length > 2) {
      throw new DOMException('full', 'QuotaExceededError')
    }
    write(key, value)
  }
  assert.equal(saveTrip(plan('苏州')), false)
  assert.equal(currentTrip().city, '苏州')
  assert.deepEqual(readHistory().map((row) => row.plan.city), ['南京', '杭州'])
})
test('skips malformed records, invalid JSON and incompatible schema', () => {
  saveTrip(plan('北京'))
  const [key, raw] = [...sessionStorage.entries].find(([name]) => name !== 'tripPlan')
  const list = JSON.parse(raw)
  sessionStorage.setItem(key, JSON.stringify([null, {}, { ...list[0], plan: { days: null } }, ...list]))
  assert.equal(readHistory().length, 1)
  sessionStorage.setItem(key, '{')
  assert.deepEqual(readHistory(), [])
  sessionStorage.setItem(key, '{"future":true}')
  assert.deepEqual(readHistory(), [])
})
test('quota failure preserves existing records and current plan', () => {
  saveTrip(plan('西安'))
  const fail = () => {
    throw new DOMException('full', 'QuotaExceededError')
  }
  sessionStorage.setItem = fail
  assert.equal(saveTrip(plan('大连')), false)
  assert.equal(currentTrip().city, '大连')
  assert.equal(readHistory()[0].plan.city, '西安')
  sessionStorage.getItem = () => {
    throw new Error('disabled')
  }
  assert.deepEqual(readHistory(), [])
})
test('a temporary read failure never overwrites previous trips', () => {
  saveTrip(plan('成都'))
  const read = sessionStorage.getItem
  sessionStorage.getItem = () => {
    throw new Error('unavailable')
  }
  assert.equal(saveTrip(plan('重庆')), false)
  assert.equal(currentTrip().city, '重庆')
  sessionStorage.getItem = read
  assert.equal(readHistory()[0].plan.city, '成都')
})

test('retains a tab history on reload and starts empty in a new tab', async () => {
  saveTrip(plan('杭州'))
  saveTrip(plan('宁波'))
  assert.equal(localStorage.entries.size, 0)
  const reloaded = await import('../src/history.ts?reload')
  assert.deepEqual(reloaded.readHistory().map((row) => row.plan.city), ['宁波', '杭州'])
  assert.equal(reloaded.currentTrip().city, '宁波')

  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: storage() })
  const newTab = await import('../src/history.ts?new-tab')
  assert.deepEqual(newTab.readHistory(), [])
  assert.equal(newTab.currentTrip(), null)
})

test('discards old persistent history and preserves unrelated browser storage', async () => {
  saveTrip(plan('上海'))
  const [key, data] = [...sessionStorage.entries].find(([name]) => name !== 'tripPlan')
  localStorage.setItem(key, data)
  localStorage.setItem('other-preference', 'saved')
  sessionStorage.removeItem(key)
  const updated = await import('../src/history.ts?upgrade')
  assert.deepEqual(updated.readHistory(), [])
  assert.equal(localStorage.getItem(key), null)
  assert.equal(localStorage.getItem('other-preference'), 'saved')
})
