import test from 'node:test'
import assert from 'node:assert/strict'
import {
  checkPreferences,
  preparePreferences,
  preferences,
  legPrice,
  routeCost,
  cleanJourney,
  hasCurrentPhoto,
  formatTripTime,
} from '../src/journey.ts'

test('shows Beijing wall time to minutes in new and previously saved journeys', () => {
  assert.equal(formatTripTime('2027-01-11T18:20:00+0800'), '2027-01-11 18:20')
  assert.equal(formatTripTime('2027-01-11T18:20'), '2027-01-11 18:20')
})

test('preserves custom preferences, clears hidden fields, and leaves original untouched', () => {
  const previous = preferences()
  previous.transportation = '其他'
  previous.accommodation = '其他'
  assert.match(checkPreferences(previous, false), /交通/)
  previous.custom.transportation = '网约车'
  assert.match(checkPreferences(previous, false), /住宿/)
  previous.custom.accommodation = '地铁附近'
  previous.custom.travelers = '摄影团'
  previous.custom.preferences = '园林'
  assert.equal(checkPreferences(previous, false), '')
  const draft = preferences(previous)
  draft.transportation = '包车'
  draft.custom.charter_daily = 450
  draft.custom.travelers = '同学'
  const result = preparePreferences(draft, true)
  assert.equal(result.custom.accommodation, '')
  assert.equal(result.custom.transportation, '')
  assert.equal(result.custom.charter_daily, 450)
  assert.equal(previous.custom.travelers, '摄影团')
  assert.equal(previous.custom.accommodation, '地铁附近')
  assert.equal(previous.custom.transportation, '网约车')
  draft.transportation = '步行'
  assert.equal(preparePreferences(draft, false).custom.charter_daily, null)
  assert.equal('stay' in cleanJourney({ stay: { name: '旧记录' } }), false)
})

test('shared car costs are not multiplied by passengers and daily or missing fares are labeled', () => {
  assert.equal(routeCost([{ mode: '打车', cost: 25, vehicles: 2 }], 5), '全团路段合计 ¥50')
  assert.equal(routeCost([{ mode: '骑行', cost: 1.5 }], 5), '全团路段合计 ¥7.5')
  assert.equal(legPrice({ mode: '打车', cost: null }), '待核价')
  assert.equal(routeCost([{ mode: '打车', cost: null }], 2), '路费待核价')
  assert.match(routeCost([{ mode: '包车', cost: null }], 4), /按日/)
})

test('replan keeps chosen hubs and drops legacy hotel policy without changing history', () => {
  const prior = { arrival_id: 'a', departure_id: 'b', policy: { hotel_id: 'h', checkin: '14:00' } }
  const draft = cleanJourney(prior)
  assert.equal(draft.arrival_id, 'a')
  assert.equal(draft.departure_id, 'b')
  assert.equal('policy' in draft, false)
  assert.equal(prior.policy.checkin, '14:00')
})

test('historic trip photos for the Shanghai Bund require the updated subject check', () => {
  const photo = { name: '外滩', official_name: '上海外滩（万国建筑博览群）', photo_verified: true, photo_revision: 2 }
  assert.equal(hasCurrentPhoto('上海市', photo), false)
  assert.equal(hasCurrentPhoto('上海市', { ...photo, photo_revision: 3 }), true)
  assert.equal(hasCurrentPhoto('上海市', { ...photo, official_name: '北外滩' }), true)
  assert.equal(hasCurrentPhoto('宁波市', { ...photo, official_name: '老外滩' }), true)
})
